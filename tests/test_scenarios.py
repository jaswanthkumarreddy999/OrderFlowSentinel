# tests/test_scenarios.py
# The real-world scenarios: the catalogue is consistent, Sentinel's rules and
# policies handle each new problem the intended way, and the simulator
# produces the new faults.

import pytest
from fastapi.testclient import TestClient

from simulator.scenarios import SCENARIOS, BY_ID
from sentinel.analysis.root_cause_agent import root_cause_agent
from sentinel.resolution.policy_engine import policy_engine
from sentinel.telemetry.models import DetectedFailure, FailureType, ResolutionAction
from evaluation.scoring import expected_action
from simulator.fault_injector import SCENARIOS as FAULTS
from simulator.services import common


def _rej(service, msg):
    return DetectedFailure(order_id="T", failure_type=FailureType.REJECTION, service=service, error_msg=msg)


# ── Catalogue ────────────────────────────────────────────────────────────────

def test_catalogue_is_uniquely_ranked():
    assert len(BY_ID) == len(SCENARIOS)
    assert sorted(s["rank"] for s in SCENARIOS) == list(range(1, len(SCENARIOS) + 1))


def test_every_injectable_fault_has_a_scenario():
    used = {s["fault"] for s in SCENARIOS if s["fault"]}
    assert set(FAULTS) - used == set()


def test_every_scenario_is_complete_and_its_fault_exists():
    for s in SCENARIOS:
        for key in ("title", "category", "stage", "outcome", "action", "customer_sees", "why", "without", "with", "solves"):
            assert s[key], (s["id"], key)
        assert s["outcome"] in ("auto", "inform", "approve")
        # every planned scenario has a playbook; only the unplanned one goes to a person
        assert (s["action"] == "escalate") == bool(s.get("unplanned")), s["id"]
        if s["fault"]:
            assert s["fault"] in FAULTS, s["id"]
            assert FAULTS[s["fault"]]["service"] == s["stage"], s["id"]


def test_policy_agrees_with_each_scenarios_promised_outcome():
    rejections = ("enrich_resubmit", "alternate_source", "reschedule", "credit_review",
                  "close_duplicate", "cancel_refund", "rebook_delivery")
    for s in (x for x in SCENARIOS if not x.get("unplanned")):
        kind = FailureType.DELAY if s["action"] == "expedite" else \
            FailureType.REJECTION if s["action"] in rejections else FailureType.API_ERROR
        p = policy_engine.check(kind, s["stage"], ResolutionAction(s["action"]))
        assert p["auto_allowed"], s["id"]
        assert (p["level"] == "auto") == (s["outcome"] == "auto"), s["id"]


# ── What Sentinel was taught ─────────────────────────────────────────────────

def test_out_of_stock_is_sourced_from_another_warehouse():
    rc = root_cause_agent.analyse(_rej("inventory", "Out of stock at the Mumbai warehouse: PROD_002 requested 1, available 0"))
    assert rc.suggested_action == ResolutionAction.ALTERNATE_SOURCE
    assert policy_engine.check(FailureType.REJECTION, "inventory", ResolutionAction.ALTERNATE_SOURCE)["auto_allowed"]


def test_no_engineer_is_rescheduled():
    rc = root_cause_agent.analyse(_rej("provisioning",
        "No field engineer available for the booked installation slot (today, 2-4 PM) in this area"))
    assert rc.suggested_action == ResolutionAction.RESCHEDULE
    assert policy_engine.check(FailureType.REJECTION, "provisioning", ResolutionAction.RESCHEDULE)["auto_allowed"]


def test_missing_confirmation_is_resent():
    f = DetectedFailure(order_id="T", failure_type=FailureType.API_ERROR, service="notification",
                        error_code=500, error_msg="Notification service crash")
    rc = root_cause_agent.analyse(f)
    assert rc.suggested_action == ResolutionAction.RETRY
    assert "confirmation" in rc.cause.lower()


def test_former_human_cases_now_have_a_playbook():
    cases = (("oms", "Duplicate order detected", ResolutionAction.CLOSE_DUPLICATE),
             ("payment", "Credit limit exceeded: order total $149.99, limit $100.00",
              ResolutionAction.CREDIT_REVIEW),
             ("provisioning", "No courier can collect the order before the promised delivery date",
              ResolutionAction.REBOOK_DELIVERY))
    for svc, msg, action in cases:
        rc = root_cause_agent.analyse(_rej(svc, msg))
        assert rc.suggested_action == action
        p = policy_engine.check(FailureType.REJECTION, svc, action)
        assert p["auto_allowed"] and p["level"] == "inform"


def test_with_no_stock_anywhere_a_human_decides():
    assert not policy_engine.check(FailureType.REJECTION, "inventory", ResolutionAction.ESCALATE)["auto_allowed"]


def test_evaluation_expects_the_new_actions():
    assert expected_action({"kind": "rejection", "reason": "Out of stock at the Mumbai warehouse"}) == "alternate_source"
    assert expected_action({"kind": "rejection", "reason": "No field engineer available"}) == "reschedule"
    assert expected_action({"kind": "rejection", "reason": "Duplicate order detected"}) == "close_duplicate"
    assert expected_action({"kind": "delay"}) == "expedite"


# ── Simulator ────────────────────────────────────────────────────────────────

@pytest.fixture
def quiet(monkeypatch):
    """Keep in-process services from sending telemetry to a running Sentinel."""
    async def _noop(event):
        return None
    monkeypatch.setattr(common, "emit_event", _noop)
    return _noop


def test_transient_fault_spares_recovery_attempts():
    f = common.FaultState()
    f.set({"type": "504", "transient": True})
    assert f.fires("504")
    token = common._IS_RECOVERY.set(True)
    try:
        assert not f.fires("504")
    finally:
        common._IS_RECOVERY.reset(token)


def test_stockout_fault_rejects_before_payment(quiet, monkeypatch):
    from simulator.services import inventory_service as inv
    monkeypatch.setattr(inv, "emit_event", quiet)
    inv.fault.set({"type": "stockout"})
    try:
        with TestClient(inv.app) as c:
            body = c.post("/check", json={"order_id": "T-STOCK", "customer_id": "CUST_001",
                                          "product_id": "PROD_002", "quantity": 1,
                                          "address": "12 MG Road, Mumbai 400001"}).json()
        assert body["status"] == "rejected"
        assert "out of stock" in body["reason"].lower()
        assert inv.truth.entries[-1]["kind"] == "rejection"
    finally:
        inv.fault.set({"type": None})


def test_install_slots_are_header_safe():
    # Slot names travel in an HTTP header (X-Install-Slot), which must be ASCII
    from simulator.services import provisioning_service as prov
    for slot in [prov.BOOKED_SLOT] + [s["slot"] for s in prov.OPEN_SLOTS]:
        slot.encode("ascii")
    assert any(s["hours_ahead"] <= 48 for s in prov.OPEN_SLOTS)


def test_dashboard_offers_every_injectable_fault():
    import re
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "dashboard" / "index.html").read_text(encoding="utf-8")
    block = html[html.index("const FAULTS = ["):]
    block = block[:block.index("];")]
    assert set(re.findall(r"id:'([a-z0-9_]+)'", block)) == set(FAULTS)


def test_every_scenario_has_a_frequency_and_business_value_rank():
    n = len(SCENARIOS)
    assert sorted(s["freq_rank"] for s in SCENARIOS) == list(range(1, n + 1))
    assert sorted(s["value_rank"] for s in SCENARIOS) == list(range(1, n + 1))
    for s in SCENARIOS:
        assert s["frequency"] in {"Very common", "Common", "Occasional", "Rare"}
        assert s["value"] in {"Critical", "High", "Medium", "Low"} and s["value_why"]


# ── An error nobody planned for ──────────────────────────────────────────────

def _unknown_422():
    return DetectedFailure(order_id="T", failure_type=FailureType.API_ERROR, service="payment",
                           error_code=422, error_msg="Unprocessable Entity — provider now "
                           "requires field 'mandate_ref'")


def test_unknown_error_has_no_rule_and_goes_to_a_person():
    rc = root_cause_agent.analyse(_unknown_422())
    assert rc.suggested_action == ResolutionAction.ESCALATE
    assert "unknown" in rc.cause.lower()
    p = policy_engine.check(FailureType.API_ERROR, "payment", ResolutionAction.ESCALATE)
    assert not p["auto_allowed"] and p["level"] == "ask"
    assert expected_action({"kind": "api_error", "code": 422}) == "escalate"


def test_ai_is_not_allowed_to_retry_a_refused_request():
    from sentinel.analysis.llm_root_cause import validate
    f = _unknown_422()
    answer = {"failing_hop": "payment", "cause": "Provider API changed", "evidence": "HTTP 422",
              "confidence": 0.9, "suggested_action": "retry", "reasoning": "Try again."}
    rc = validate(f, answer, root_cause_agent.analyse(f))
    assert rc.suggested_action == ResolutionAction.ESCALATE
    assert "refused" in rc.reasoning


def test_payment_produces_the_unplanned_422(quiet, monkeypatch):
    from simulator.services import payment_service as pay
    monkeypatch.setattr(pay, "emit_event", quiet)
    pay.fault.set({"type": "422"})
    try:
        with TestClient(pay.app) as c:
            body = c.post("/charge", json={"order_id": "T-422", "customer_id": "CUST_001",
                                           "product_id": "PROD_001", "quantity": 1,
                                           "address": "12 MG Road, Mumbai 400001"}).json()
        assert body["status_code"] == 422
    finally:
        pay.fault.set({"type": None})
