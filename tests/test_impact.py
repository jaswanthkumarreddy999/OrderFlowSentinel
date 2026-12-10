# tests/test_impact.py
# Business impact: recovered-order value and SLA breaches avoided.
from types import SimpleNamespace as E

from sentinel.impact import ORDER_SLA_S, business_impact


def inc(oid, ftype="api_error", at=1.0, success=True, action="retry", level="auto"):
    return {"failure": {"order_id": oid, "failure_type": ftype, "detected_at": at},
            "resolution": {"success": success, "action": action, "level": level}}


def timeline(placed=0.0, activated=None):
    ev = [E(event="order_initiated", timestamp=placed)]
    if activated is not None:
        ev.append(E(event="order_activated", timestamp=activated))
    return ev


def test_recovered_in_time_counts_as_value_and_avoided_breach():
    r = business_impact({"A": timeline(0, 5)}, [inc("A")], {"A": 299.99})
    assert r["orders_at_risk"] == 1 and r["orders_recovered"] == 1
    assert r["value_recovered"] == 299.99
    assert r["breaches_without_sentinel"] == 1 and r["breaches_with_sentinel"] == 0
    assert r["breach_reduction_pct"] == 100.0


def test_never_activated_is_a_breach_and_no_value():
    r = business_impact({"A": timeline(0)}, [inc("A", success=False, action="escalate")],
                        {"A": 599.99})
    assert r["orders_recovered"] == 0 and r["value_recovered"] == 0
    assert r["value_at_risk"] == 599.99 and r["breaches_with_sentinel"] == 1


def test_recovered_too_late_still_breaches():
    r = business_impact({"A": timeline(0, ORDER_SLA_S + 60)},
                        [inc("A", success=True, action="escalate", level="ask")], {"A": 100.0})
    assert r["orders_recovered"] == 1 and r["recovered_after_a_yes"] == 1
    assert r["breaches_with_sentinel"] == 1


def test_delays_duplicates_and_after_activation_failures_are_not_at_risk():
    timelines = {"D": timeline(0, 20), "X": timeline(0), "N": timeline(0, 3)}
    incidents = [inc("D", ftype="delay", action="expedite"),
                 inc("X", ftype="rejection", action="close_duplicate"),
                 inc("N", at=4.0, action="retry")]          # notification failed after activation
    r = business_impact(timelines, incidents, {"D": 1, "X": 1, "N": 1})
    assert r["orders_at_risk"] == 0 and r["breach_reduction_pct"] is None
