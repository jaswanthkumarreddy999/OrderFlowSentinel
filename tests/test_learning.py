# tests/test_learning.py
# The learning loop: a fix that keeps failing for the same error stops running
# automatically (a person is asked instead) until it works again.
import asyncio

from sentinel.feedback import feedback_store as fb
from sentinel.resolution import resolution_engine as re_mod
from sentinel.resolution.actions import escalate_action, retry_action
from sentinel.telemetry.models import (
    DetectedFailure, FailureType, Resolution, ResolutionAction, RootCause,
)

SIG = ("payment", "api_error", 504, "retry")


def fresh():
    return fb.FeedbackStore()


def test_three_failures_in_a_row_stop_the_fix():
    s = fresh()
    assert s.record_attempt(*SIG, False, "O1", ts=100) is None
    assert s.record_attempt(*SIG, False, "O2", ts=101) is None
    stop = s.record_attempt(*SIG, False, "O3", ts=102)
    assert stop and stop["orders"] == ["O1", "O2", "O3"] and "payment 504" in stop["reason"]
    assert s.demoted(*SIG, now=103)
    # reported once, not on every later failure
    assert s.record_attempt(*SIG, False, "O4", ts=104) is None
    assert s.demoted(*SIG, now=105)["failures"] == 4


def test_a_success_breaks_the_streak():
    s = fresh()
    for i, ok in enumerate([False, False, True, False, False]):
        s.record_attempt(*SIG, ok, f"O{i}", ts=100 + i)
    assert s.demoted(*SIG, now=110) is None


def test_an_approved_try_that_works_turns_it_back_on():
    s = fresh()
    for i in range(3):
        s.record_attempt(*SIG, False, f"O{i}", ts=100 + i)
    assert s.demoted(*SIG, now=104)
    s.record_attempt(*SIG, True, "O9", by="person", ts=105)
    assert s.demoted(*SIG, now=106) is None


def test_old_failures_are_forgotten():
    s = fresh()
    for i in range(3):
        s.record_attempt(*SIG, False, f"O{i}", ts=100 + i)
    assert s.demoted(*SIG, now=100 + fb.LEARN_WINDOW_S + 10) is None


def test_other_errors_and_per_order_fixes_are_not_affected():
    s = fresh()
    for i in range(3):
        s.record_attempt(*SIG, False, f"O{i}", ts=100 + i)
    assert s.demoted("payment", "api_error", 500, "retry", now=104) is None
    # an address fix failing says the address was bad, not that the fix is broken
    for i in range(5):
        assert s.record_attempt("provisioning", "rejection", 422, "enrich_resubmit",
                                False, f"A{i}", ts=100 + i) is None
    assert s.demoted("provisioning", "rejection", 422, "enrich_resubmit", now=110) is None


def test_learning_view_lists_stopped_fixes_first():
    s = fresh()
    s.record_attempt("inventory", "api_error", 503, "retry", True, "I1", ts=100)
    for i in range(3):
        s.record_attempt(*SIG, False, f"O{i}", ts=101 + i)
    rows = s.learning(now=110)
    assert rows[0]["service"] == "payment" and rows[0]["stopped"]
    assert rows[1]["stopped"] is None and rows[1]["success_rate"] == 1.0


def test_engine_asks_instead_of_retrying_once_learned(monkeypatch):
    s = fresh()
    for i in range(3):
        s.record_attempt(*SIG, False, f"O{i}")
    monkeypatch.setattr(re_mod, "feedback_store", s)

    async def must_not_retry(*a, **kw):
        raise AssertionError("retry should not run")
    monkeypatch.setattr(retry_action, "execute", must_not_retry)
    asked = {}

    async def fake_escalate(failure, rc, od, why=""):
        asked["why"] = why
        return Resolution(order_id=failure.order_id, action=ResolutionAction.ESCALATE,
                          description="asked", auto_applied=False, success=False, level="ask")
    monkeypatch.setattr(escalate_action, "execute", fake_escalate)

    f = DetectedFailure(order_id="O9", failure_type=FailureType.API_ERROR, service="payment",
                        error_code=504, error_msg="Gateway Timeout")
    rc = RootCause(order_id="O9", failing_hop="payment", cause="gateway down", evidence="504",
                   confidence=0.9, suggested_action=ResolutionAction.RETRY)
    res = asyncio.run(re_mod.resolution_engine.resolve(f, rc, {"order_id": "O9"}))
    assert res.action == ResolutionAction.ESCALATE
    assert "learned from outcomes" in asked["why"]
