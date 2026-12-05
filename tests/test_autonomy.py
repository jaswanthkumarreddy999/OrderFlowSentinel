# tests/test_autonomy.py
# Sentinel acting like a human operator: risk levels, the notification centre
# (clear YES/NO questions with a safe default), duplicates, and turning a fix
# that did not work into one question instead of an open-ended escalation.

import asyncio
import time

import pytest

from sentinel import notify, storage
from sentinel.resolution import autonomy, resolution_engine as re_mod
from sentinel.resolution.actions import close_duplicate_action, retry_action
from sentinel.state import state
from sentinel.telemetry.collector import collector
from sentinel.telemetry.models import (
    DetectedFailure, FailureType, OrderEvent, Resolution, ResolutionAction, RootCause,
)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A private database and an empty notification centre for each test."""
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(storage, "_conn", None)
    notify.recent.clear()
    notify._handlers.clear()
    yield
    notify.recent.clear()
    notify._handlers.clear()


# ── risk levels ──────────────────────────────────────────────────────────────

def test_small_credit_overage_is_approved_large_is_asked():
    assert autonomy.credit_level(105.0, 100.0)[0] == autonomy.INFORM
    assert autonomy.credit_level(149.99, 100.0)[0] == autonomy.ASK
    assert autonomy.credit_level(10.0, 0.0)[0] == autonomy.ASK


def test_refunds_above_the_limit_need_approval():
    assert autonomy.refund_level(299.99)[0] == autonomy.INFORM
    assert autonomy.refund_level(autonomy.REFUND_AUTO_LIMIT + 1)[0] == autonomy.ASK


# ── notification centre ──────────────────────────────────────────────────────

def _ask(timeout_s=900):
    done = []

    async def yes():
        done.append("YES")
        return "did the yes thing"

    async def no():
        done.append("NO")
        return "did the safe thing"

    nid = notify.ask("finance", "O1", "Approve?", what_happened="Something risky.",
                     recommendation="approve", yes=("approve it", yes),
                     no=("keep it on hold", no), default="NO", timeout_s=timeout_s)
    return nid, done


def test_a_question_is_one_clear_yes_no_message(db):
    nid, _ = _ask()
    msg = notify.get(nid)["message"]
    for part in ("What happened: Something risky.", "Sentinel recommends: approve",
                 "Reply YES to approve it.", "Reply NO to keep it on hold.", "No answer by"):
        assert part in msg
    assert msg.rstrip().endswith("Sentinel will keep it on hold.")


def test_answering_runs_that_choice_once(db):
    nid, done = _ask()
    rec = run(notify.answer(nid, "yes", by="finance"))
    assert done == ["YES"]
    assert rec["status"] == "answered" and rec["outcome"] == "did the yes thing"
    with pytest.raises(ValueError):
        run(notify.answer(nid, "NO"))
    assert done == ["YES"]


def test_no_answer_in_time_takes_the_safe_default(db):
    nid, done = _ask(timeout_s=0)
    run(notify.expire_due())
    rec = notify.get(nid)
    assert done == ["NO"]
    assert rec["status"] == "defaulted" and rec["answered_by"] == "timeout"


def test_customer_message_survives_a_down_notification_service(db, monkeypatch):
    monkeypatch.setitem(notify.SERVICE_URLS, "notification", "http://127.0.0.1:1")
    nid = run(notify.tell_customer("O1", "Hello", {"customer_id": "C1"}))
    assert notify.get(nid)["delivered"] is False


# ── duplicates ───────────────────────────────────────────────────────────────

def test_duplicate_keeps_only_an_earlier_identical_order(db):
    now = time.time()
    order = {"customer_id": "CDUP", "product_id": "PDUP"}
    for oid, ts in (("FIRST", now - 5), ("COPY", now), ("LATER", now + 5)):
        state.order_data[oid] = {"order_id": oid, **order}
        collector.record(OrderEvent(order_id=oid, service="api_gateway",
                                    event="order_initiated", timestamp=ts))
    try:
        assert close_duplicate_action.earlier_twin("COPY", order) == "FIRST"
        assert close_duplicate_action.earlier_twin("FIRST", order) is None
    finally:
        for oid in ("FIRST", "COPY", "LATER"):
            state.order_data.pop(oid, None)
            collector._events.pop(oid, None)


# ── a fix that did not work becomes one question ─────────────────────────────

def test_a_failed_routine_fix_asks_the_owner(db, monkeypatch):
    async def failing(failure, order_data):
        return Resolution(order_id=failure.order_id, action=ResolutionAction.RETRY,
                          description="Retry exhausted.", auto_applied=True, success=False,
                          result="exhausted")
    monkeypatch.setattr(retry_action, "execute", failing)
    f = DetectedFailure(order_id="O9", failure_type=FailureType.API_ERROR, service="payment",
                        error_code=504, error_msg="Gateway Timeout")
    rc = RootCause(order_id="O9", failing_hop="payment", cause="timeout", evidence="504",
                   confidence=0.9, suggested_action=ResolutionAction.RETRY)
    res = run(re_mod.resolution_engine.resolve(f, rc, {"order_id": "O9"}))
    assert res.level == autonomy.ASK and not res.success
    q = notify.get(res.notifications[0])
    assert q["audience"] == "on_call" and q["status"] == "waiting"
    assert "Reply YES to let Sentinel try the payment step once more now." in q["message"]
