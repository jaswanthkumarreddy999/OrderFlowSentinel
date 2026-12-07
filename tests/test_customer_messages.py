# tests/test_customer_messages.py
# When Sentinel changes something the customer chose, it tells them:
#   - a corrected pincode (information only; nothing sent if only the format changed)
#   - a moved installation slot (the field operations lead is informed as well)

import asyncio

from sentinel.resolution.actions import enrich_action, reschedule_action
from sentinel.resolution.autonomy import AUTO, INFORM
from sentinel.telemetry.models import DetectedFailure, FailureType, ResolutionAction


def run(coro):
    return asyncio.run(coro)


class FakeResp:
    def __init__(self, body, status=200):
        self._body, self.status_code, self.content = body, status, b"x"

    def json(self):
        return self._body


class FakeClient:
    """Stands in for httpx.AsyncClient: every GET/POST gets the same canned reply."""
    reply = {}

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, *a, **kw):
        return FakeResp(FakeClient.reply)

    async def get(self, *a, **kw):
        return FakeResp(FakeClient.reply)


def capture_customer_messages(monkeypatch, module):
    sent = []

    async def tell_customer(order_id, message, order_data=None):
        sent.append((order_id, message))
        return len(sent)
    monkeypatch.setattr(module.notify, "tell_customer", tell_customer)
    return sent


def rejection(service="provisioning", msg="Address validation failed"):
    return DetectedFailure(order_id="ORD-1", failure_type=FailureType.REJECTION,
                           service=service, error_msg=msg)


# ── Pincode ──────────────────────────────────────────────────────────────────

def _enrich(monkeypatch, pin_is_right: bool):
    async def no_llm(_):
        return None

    async def matches(pin, places):
        return pin_is_right

    async def lookup(place):
        return "517501", "India Post"
    monkeypatch.setattr(enrich_action, "parse_address", no_llm)
    monkeypatch.setattr(enrich_action, "pincode_matches_place", matches)
    monkeypatch.setattr(enrich_action, "lookup_pincode_api", lookup)
    monkeypatch.setattr(enrich_action.httpx, "AsyncClient", FakeClient)
    FakeClient.reply = {"status": "ok"}
    sent = capture_customer_messages(monkeypatch, enrich_action)
    res = run(enrich_action.execute(rejection(), {"order_id": "ORD-1",
                                                  "address": "9 Temple Road, Tirupati, 110001"}))
    return res, sent


def test_customer_is_told_when_the_pincode_is_corrected(monkeypatch):
    res, sent = _enrich(monkeypatch, pin_is_right=False)
    assert res.success and res.action == ResolutionAction.ENRICH_RESUBMIT
    assert res.level == INFORM and res.notifications == [1]
    assert len(sent) == 1
    msg = sent[0][1]
    assert "110001" in msg and "517501" in msg and "contact us" in msg


def test_no_message_when_only_the_format_changed(monkeypatch):
    res, sent = _enrich(monkeypatch, pin_is_right=True)
    assert res.success and res.level == AUTO
    assert sent == [] and res.notifications == []


# ── Installation slot ────────────────────────────────────────────────────────

def test_customer_gets_the_new_installation_slot(monkeypatch):
    FakeClient.reply = {"booked": "today, 2-4 PM",
                        "open": [{"slot": "in 3 days, 9-11 AM", "hours_ahead": 70},
                                 {"slot": "tomorrow, 10 AM-12 PM", "hours_ahead": 20}]}
    monkeypatch.setattr(reschedule_action.httpx, "AsyncClient", FakeClient)

    async def booked(*a, **kw):
        return True, 1, None
    monkeypatch.setattr(reschedule_action, "call_with_backoff", booked)
    sent = capture_customer_messages(monkeypatch, reschedule_action)

    res = run(reschedule_action.execute(
        rejection(msg="No field engineer available for the booked installation slot"),
        {"order_id": "ORD-1", "customer_id": "CUST_001"}))
    assert res.success and res.action == ResolutionAction.RESCHEDULE
    assert res.notifications == [1]
    msg = sent[0][1]
    assert "today, 2-4 PM" in msg and "tomorrow, 10 AM-12 PM" in msg   # earliest slot within 48 h
    assert res.level == AUTO     # the resolution engine then informs field operations
