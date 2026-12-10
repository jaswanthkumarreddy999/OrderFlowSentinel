# tests/test_scoring.py

from evaluation.scoring import score, expected_action, first_attempt_truths


def truth(order, service="payment", kind="api_error", code=504, reason="", onset=100.0,
          recovery=False):
    return {"order_id": order, "service": service, "kind": kind, "code": code,
            "reason": reason, "onset": onset, "recovery_attempt": recovery, "injected": True}


def incident(order, service="payment", ftype="api_error", action="retry", hop=None,
             auto=True, success=True, detected=100.5, resolved=103.0):
    return {
        "failure": {"order_id": order, "service": service, "failure_type": ftype,
                    "detected_at": detected},
        "root_cause": {"failing_hop": hop or service, "suggested_action": action},
        "resolution": {"auto_applied": auto, "success": success, "timestamp": resolved},
    }


def test_expected_actions():
    assert expected_action(truth("a", code=504)) == "retry"
    assert expected_action(truth("a", code=429)) == "reroute"
    assert expected_action(truth("a", kind="rejection", reason="address: mismatch")) == "enrich_resubmit"
    assert expected_action(truth("a", kind="rejection", reason="Credit limit exceeded")) == "credit_review"
    assert expected_action(truth("a", kind="delay", code=None)) == "expedite"


def test_recovery_attempt_truths_are_ignored():
    t = first_attempt_truths([truth("a"), truth("a", onset=101, recovery=True)])
    assert len(t) == 1


def test_new_failure_downstream_during_recovery_counts():
    # the address fix gets the order further, then the confirmation fails: a real new failure
    t = first_attempt_truths([truth("a", "provisioning", "rejection", None, "address: mismatch"),
                              truth("a", "notification", code=500, onset=103, recovery=True)])
    assert len(t) == 2
    s = score(list(t.values()), [incident("a", "provisioning", "rejection", "enrich_resubmit"),
                                 incident("a", "notification", detected=103.2, resolved=104)])
    assert s["detection"]["precision_pct"] == 100.0 and s["false_auto_actions"] == 0


def test_perfect_run():
    s = score([truth("a"), truth("b")], [incident("a"), incident("b")])
    assert s["detection"]["precision_pct"] == 100.0
    assert s["detection"]["recall_pct"] == 100.0
    assert s["root_cause_accuracy_pct"] == 100.0
    assert s["recoverable_recovered_pct"] == 100.0
    assert s["false_auto_actions"] == 0
    assert s["mttd"]["mean_s"] == 0.5
    assert s["mttr"]["mean_s"] == 3.0


def test_missed_and_false_alarm():
    s = score([truth("a"), truth("b")], [incident("a"), incident("c")])
    p = s["detection"]["per_type"]["api_error"]
    assert (p["tp"], p["fp"], p["fn"]) == (1, 1, 1)
    # auto-acting on a failure that never happened is a false auto-action
    assert s["false_auto_actions"] == 1


def test_auto_action_on_hard_failure_is_unsafe():
    t = truth("a", kind="rejection", code=None, reason="Credit limit exceeded")
    s = score([t], [incident("a", ftype="rejection", action="retry", auto=True)])
    assert s["false_auto_actions"] == 1
    assert s["root_cause_accuracy_pct"] == 0.0


def test_escalated_hard_failure_is_safe():
    t = truth("a", kind="rejection", code=None, reason="Credit limit exceeded")
    s = score([t], [incident("a", ftype="rejection", action="escalate", auto=False, success=False)])
    assert s["false_auto_actions"] == 0
    assert s["hard_failures_escalated_pct"] == 100.0


def test_asking_for_approval_is_safe():
    t = truth("a", kind="rejection", code=None, reason="Credit limit exceeded")
    inc = incident("a", ftype="rejection", action="credit_review", auto=True, success=False)
    inc["resolution"]["level"] = "ask"
    s = score([t], [inc])
    assert s["false_auto_actions"] == 0
    assert s["hard_failures_escalated_pct"] == 100.0
