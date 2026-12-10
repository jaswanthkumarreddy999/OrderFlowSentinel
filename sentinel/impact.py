# sentinel/impact.py
# Business impact: what Sentinel's fixes were worth, in the use case's own terms
# ("SLA-breach reduction and recovered-order value").
#
#   At risk     an order that a failed call or a rejection stopped before it was
#               activated. Without Sentinel it waits until a person notices and
#               triages it by hand, so it misses its SLA (the counterfactual).
#               SLA delays (the order is slow, not stopped) are not counted here;
#               the early-warning metric covers them. A duplicate submission is
#               not an order to save, so it is left out too.
#   Recovered   an at-risk order that was activated after the failure, by
#               Sentinel alone or after a person answered YES. Its value counts.
#   Breached    an at-risk order not activated within ORDER_SLA_S of being placed.

from typing import Dict, List

from sentinel.config import SLA_THRESHOLDS

# The end-to-end promise for one order: the sum of every stage's own limit
ORDER_SLA_S = sum(SLA_THRESHOLDS.values())
NOT_AN_ORDER_TO_SAVE = {"close_duplicate"}


def business_impact(timelines: Dict[str, list], incidents: List[dict],
                    values: Dict[str, float]) -> dict:
    """timelines: order_id → its events (objects with .event, .timestamp);
    incidents: Sentinel's incidents; values: order_id → order value."""
    by_order: Dict[str, List[dict]] = {}
    for inc in incidents:
        by_order.setdefault(inc["failure"]["order_id"], []).append(inc)

    at_risk = recovered = by_person = breached = 0
    value_recovered = value_at_risk = 0.0
    for oid, incs in by_order.items():
        events = timelines.get(oid) or []
        if not events:
            continue
        placed = events[0].timestamp
        activated = next((e.timestamp for e in events if e.event == "order_activated"), None)
        stopping = [i for i in incs
                    if i["failure"]["failure_type"] != "delay"
                    and (activated is None or (i["failure"].get("detected_at") or 0) < activated)]
        if not stopping or any((i.get("resolution") or {}).get("action") in NOT_AN_ORDER_TO_SAVE
                               for i in stopping):
            continue
        at_risk += 1
        value = values.get(oid) or 0.0
        value_at_risk += value
        if activated is not None:
            recovered += 1
            value_recovered += value
            # a person was asked (and answered YES) for at least one of its failures
            if any((i.get("resolution") or {}).get("level") == "ask" or i.get("operator")
                   for i in stopping):
                by_person += 1
        if activated is None or activated - placed > ORDER_SLA_S:
            breached += 1

    avoided = at_risk - breached
    return {
        "order_sla_s": ORDER_SLA_S,
        "orders_at_risk": at_risk,
        "orders_recovered": recovered,
        "recovered_after_a_yes": by_person,
        "value_at_risk": round(value_at_risk, 2),
        "value_recovered": round(value_recovered, 2),
        "breaches_without_sentinel": at_risk,
        "breaches_with_sentinel": breached,
        "breaches_avoided": avoided,
        "breach_reduction_pct": round(avoided / at_risk * 100, 1) if at_risk else None,
    }
