# tests/test_llm_agent.py
# Claude paths, tested with a stubbed API — no key or network needed.
import asyncio

from sentinel import llm
from sentinel.analysis import llm_root_cause
from sentinel.resolution import address_llm
from sentinel.resolution.actions import enrich_action
from sentinel.telemetry.models import DetectedFailure, FailureType, ResolutionAction, OrderEvent


def failure(**kw):
    base = dict(order_id="ORD-1", failure_type=FailureType.API_ERROR, service="payment",
                error_code=504, error_msg="Gateway Timeout — payment provider unreachable")
    return DetectedFailure(**{**base, **kw})


class StubLLM:
    """Temporarily replace sentinel.llm with a scripted Claude."""
    def __init__(self, answer=None, error=None, enabled=True):
        self.answer, self.error, self.on, self.calls = answer, error, enabled, 0

    async def structured(self, system, user, schema, max_tokens=4000):
        self.calls += 1
        if self.error:
            raise llm.LLMUnavailable(self.error)
        return dict(self.answer)

    def __enter__(self):
        self._saved = (llm.enabled, llm.structured)
        llm.enabled = lambda: self.on
        llm.structured = self.structured
        llm_root_cause._cache.clear()
        address_llm._cache.clear()
        return self

    def __exit__(self, *exc):
        llm.enabled, llm.structured = self._saved


GOOD = {"failing_hop": "payment", "cause": "Payment provider timed out.",
        "evidence": "payment returned 504 at +0.4s.", "confidence": 0.9,
        "suggested_action": "retry", "reasoning": "Transient gateway timeout; retry is safe."}

EVENTS = [OrderEvent(order_id="ORD-1", service="api_gateway", event="order_initiated", timestamp=100.0),
          OrderEvent(order_id="ORD-1", service="payment", event="api_error", timestamp=100.4,
                     status_code=504, error="Gateway Timeout")]


def run(coro):
    return asyncio.run(coro)


def test_uses_claude_when_available():
    with StubLLM(GOOD) as stub:
        rc = run(llm_root_cause.analyse(failure(), EVENTS))
    assert stub.calls == 1
    assert rc.source == "claude"
    assert rc.suggested_action == ResolutionAction.RETRY
    assert rc.rule_action == ResolutionAction.RETRY      # rules agree
    assert rc.reasoning


def test_falls_back_to_rules_when_disabled():
    with StubLLM(GOOD, enabled=False) as stub:
        rc = run(llm_root_cause.analyse(failure(), EVENTS))
    assert stub.calls == 0
    assert rc.source == "rules"
    assert rc.suggested_action == ResolutionAction.RETRY


def test_falls_back_to_rules_on_api_error():
    with StubLLM(error="RateLimitError"):
        rc = run(llm_root_cause.analyse(failure(), EVENTS))
    assert rc.source == "rules"
    assert "RateLimitError" in rc.fallback_reason


def test_rejects_unknown_service():
    with StubLLM({**GOOD, "failing_hop": "database"}):
        rc = run(llm_root_cause.analyse(failure(), EVENTS))
    assert rc.source == "rules"


def test_low_confidence_is_downgraded_to_escalate():
    with StubLLM({**GOOD, "confidence": 0.3}):
        rc = run(llm_root_cause.analyse(failure(), EVENTS))
    assert rc.source == "claude"
    assert rc.suggested_action == ResolutionAction.ESCALATE
    assert "downgraded" in rc.reasoning


def test_confidence_is_clamped():
    with StubLLM({**GOOD, "confidence": 7}):
        rc = run(llm_root_cause.analyse(failure(), EVENTS))
    assert rc.confidence == 1.0


def test_same_outage_is_diagnosed_once():
    with StubLLM(GOOD) as stub:
        a = run(llm_root_cause.analyse(failure(order_id="A"), EVENTS))
        b = run(llm_root_cause.analyse(failure(order_id="B"), EVENTS))
    assert stub.calls == 1
    assert (a.order_id, b.order_id) == ("A", "B")


def test_address_parse_unavailable_returns_none():
    with StubLLM(error="no key"):
        assert run(address_llm.parse_address("12 MG Road, Mumbai 400001")) is None


def test_non_address_escalates_without_resubmitting():
    answer = {"is_address": False, "street": "", "locality": "", "town": "", "district": "",
              "state": "", "pincode_in_text": "", "confidence": 0.95, "notes": "No place name."}
    with StubLLM(answer):
        res = run(enrich_action.execute(failure(failure_type=FailureType.REJECTION,
                                                service="provisioning", error_code=None),
                                        {"order_id": "ORD-1", "address": "bad-address-no-postcode"}))
    assert res.action == ResolutionAction.ESCALATE
    assert res.success is False and res.auto_applied is False


def test_ambiguous_address_is_not_auto_corrected():
    answer = {"is_address": True, "street": "5 Main Rd", "locality": "", "town": "Rampur",
              "district": "", "state": "", "pincode_in_text": "", "confidence": 0.4,
              "notes": "Several towns named Rampur."}
    with StubLLM(answer):
        res = run(enrich_action.execute(failure(failure_type=FailureType.REJECTION,
                                                service="provisioning", error_code=None),
                                        {"order_id": "ORD-1", "address": "5 Main Rd Rampur"}))
    assert res.result == "low_confidence — escalated"


def test_replays_saved_answer_when_llm_runs_out():
    with StubLLM(GOOD):
        run(llm_root_cause.analyse(failure(), EVENTS))          # live answer → saved
    with StubLLM(error="RateLimitError: quota exhausted"):
        rc = run(llm_root_cause.analyse(failure(order_id="ORD-2"), EVENTS))
    assert rc.source == "claude" and rc.replayed
    assert rc.order_id == "ORD-2"
    assert rc.suggested_action == ResolutionAction.RETRY
    assert "quota exhausted" in rc.fallback_reason
    with StubLLM(GOOD, enabled=False) as stub:                  # no provider at all
        rc = run(llm_root_cause.analyse(failure(order_id="ORD-3"), EVENTS))
    assert stub.calls == 0 and rc.replayed and rc.source == "claude"


def test_saved_answers_survive_a_restart():
    from sentinel import llm_memory
    with StubLLM(GOOD):
        run(llm_root_cause.analyse(failure(), EVENTS))
    llm_memory._data = None                                     # as if the app restarted
    with StubLLM(error="RateLimitError"):
        rc = run(llm_root_cause.analyse(failure(), EVENTS))
    assert rc.replayed


def test_replayed_address_parse():
    parsed = {"is_address": True, "street": "9 Temple Road", "locality": "", "town": "Tirupati",
              "district": "Tirupati", "state": "Andhra Pradesh", "pincode_in_text": "110001",
              "confidence": 0.95, "notes": "", "_provider": "gemini"}
    with StubLLM(parsed):
        run(address_llm.parse_address("9 Temple Road, Tirupati, 110001"))
    with StubLLM(error="RateLimitError"):
        out = run(address_llm.parse_address("9 Temple Road, Tirupati, 110001"))
    assert out["town"] == "Tirupati" and out["_replayed"]



def test_a_slow_stage_is_never_retried():
    slow = failure(failure_type=FailureType.DELAY, error_code=None,
                   error_msg="SLA breach: payment still processing after 8.2s (limit 8s)")
    with StubLLM({**GOOD, "suggested_action": "retry"}):
        rc = run(llm_root_cause.analyse(slow, EVENTS))
    assert rc.suggested_action == ResolutionAction.EXPEDITE
    assert "still running" in rc.reasoning
