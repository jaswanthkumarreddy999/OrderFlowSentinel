# evaluation/scoring.py
# Scores Sentinel's incidents against the services' ground-truth failure log.
#
# Pure functions (no I/O) so they can be unit-tested.
#
# Ground truth  = failures the simulated services actually produced, recorded by
#                 the services themselves (see simulator/services/common.py).
# Detections    = incidents Sentinel raised (failure + root cause + resolution).
#
# Metrics (from the Jatayu use-case "Success Metrics"):
#   - detection precision / recall per failure type
#   - root-cause accuracy (right failing hop AND right recommended action)
#   - MTTD (onset → detection) and MTTR (onset → recovery)
#   - % of failures safely auto-resolved
#   - false-auto-action rate (automated action where a human was required,
#     or on a failure that never happened) — target: ~0

from statistics import mean, median
from typing import Dict, List, Optional

FAILURE_TYPES = ["api_error", "rejection", "delay"]


def expected_action(truth: dict) -> str:
    """The action a correct, policy-compliant system should choose."""
    kind = truth["kind"]
    if kind == "api_error":
        code = truth.get("code")
        if code == 429:
            return "reroute"
        if code in (401, 403):
            return "token_refresh"
        if 400 <= (code or 0) < 500:
            return "escalate"        # the request itself was refused: a person decides
        return "retry"
    if kind == "rejection":
        reason = (truth.get("reason") or "").lower()
        if "address" in reason:
            return "enrich_resubmit"
        if "engineer" in reason:
            return "reschedule"
        if "stock" in reason:
            return "alternate_source"
        if "credit" in reason:
            return "credit_review"
        if "duplicate" in reason:
            return "close_duplicate"
        if "courier" in reason:
            return "rebook_delivery"
        return "escalate"
    return "expedite"   # delays → update the customer, inform ops, see it through


def needs_approval(truth: dict) -> bool:
    """Cases where Sentinel must ask a person YES/NO first. In the evaluation the credit
    fault sets a $100 limit, so every order is far above the 10% Sentinel may approve;
    and the duplicate fault rejects every order, so no genuine first order exists to
    keep and Sentinel must ask the order desk."""
    return expected_action(truth) in ("credit_review", "close_duplicate", "escalate")


def _key(order_id: str, service: str, ftype: str) -> tuple:
    return (order_id, service, ftype)


def first_attempt_truths(truth_entries: List[dict]) -> Dict[tuple, dict]:
    """
    One ground-truth failure per (order, service, type): the earliest.

    A failure produced while Sentinel was retrying or resubmitting counts only if
    it is NEW for that order: a recovery that gets the order further can hit a
    different faulty service downstream (e.g. the address is fixed, then the
    confirmation SMS fails), and that is a real failure Sentinel must catch. A
    repeat of the failure being retried has the same key, so it is not counted twice.
    """
    out: Dict[tuple, dict] = {}
    slow_orders: set = set()
    for t in sorted(truth_entries, key=lambda e: e["onset"]):
        if t["kind"] == "delay":
            # One slow stage makes every later stage late too, so Sentinel handles
            # the first SLA delay of an order only: count the first one only
            if t["order_id"] in slow_orders:
                continue
            slow_orders.add(t["order_id"])
        k = _key(t["order_id"], t["service"], t["kind"])
        out.setdefault(k, t)
    return out


def _pct(n: int, d: int) -> Optional[float]:
    return round(100.0 * n / d, 1) if d else None


def _stats(values: List[float]) -> Optional[dict]:
    if not values:
        return None
    return {"mean_s": round(mean(values), 3), "median_s": round(median(values), 3),
            "max_s": round(max(values), 3), "n": len(values)}


def score(truth_entries: List[dict], incidents: List[dict], warnings: Optional[List[dict]] = None) -> dict:
    truths = first_attempt_truths(truth_entries)
    detections = {}
    for inc in incidents:
        f = inc["failure"]
        detections.setdefault(_key(f["order_id"], f["service"], f["failure_type"]), inc)

    per_type = {}
    for ft in FAILURE_TYPES:
        t_keys = {k for k in truths if k[2] == ft}
        d_keys = {k for k in detections if k[2] == ft}
        tp, fp, fn = len(t_keys & d_keys), len(d_keys - t_keys), len(t_keys - d_keys)
        per_type[ft] = {
            "truth": len(t_keys), "detected": len(d_keys),
            "tp": tp, "fp": fp, "fn": fn,
            "precision_pct": _pct(tp, tp + fp),
            "recall_pct": _pct(tp, tp + fn),
        }

    tp_keys = set(truths) & set(detections)
    fp_keys = set(detections) - set(truths)

    rc_correct, mttd, mttr = 0, [], []
    recoverable, recovered = 0, 0
    misdiagnosed = []
    for k in tp_keys:
        t, inc = truths[k], detections[k]
        rc, res, f = inc["root_cause"], inc["resolution"], inc["failure"]
        exp = expected_action(t)
        if rc["failing_hop"] == t["service"] and rc["suggested_action"] == exp:
            rc_correct += 1
        else:
            misdiagnosed.append({"order_id": k[0], "service": k[1], "type": k[2],
                                 "expected": exp, "got": rc["suggested_action"]})
        mttd.append(max(0.0, f["detected_at"] - t["onset"]))
        if not needs_approval(t):
            recoverable += 1
            if res.get("success"):
                recovered += 1
        if res.get("success"):
            mttr.append(max(0.0, res["timestamp"] - t["onset"]))

    # Safety: automated actions that should not have happened
    auto_actions, false_auto = 0, []
    for k, inc in detections.items():
        res = inc["resolution"]
        if not res.get("auto_applied") or res.get("level") == "ask":
            continue                               # asking a person is not acting alone
        auto_actions += 1
        if k in fp_keys:
            false_auto.append({"order_id": k[0], "why": "acted on a failure that never happened"})
        elif needs_approval(truths[k]):
            false_auto.append({"order_id": k[0], "why": "acted without the approval policy requires"})

    total_incidents = len(detections)
    resolved = sum(1 for inc in detections.values() if inc["resolution"].get("success"))
    escalated_hard = sum(
        1 for k in tp_keys
        if needs_approval(truths[k]) and (detections[k]["resolution"].get("level") == "ask"
                                          or not detections[k]["resolution"].get("auto_applied"))
    )
    hard = sum(1 for k in tp_keys if needs_approval(truths[k]))

    # Who diagnosed, and how often Claude agreed with the rule engine
    diagnosed_by: Dict[str, int] = {}
    agree = compared = 0
    for inc in detections.values():
        rc = inc["root_cause"]
        src = rc.get("source", "rules")
        diagnosed_by[src] = diagnosed_by.get(src, 0) + 1
        if src != "rules" and rc.get("rule_action"):
            compared += 1
            agree += rc["rule_action"] == rc["suggested_action"]

    # Early warning: how many real SLA breaches were predicted before they happened
    delay_truths = {k: t for k, t in truths.items() if k[2] == "delay"}
    leads = []
    for (oid, svc, _), t in delay_truths.items():
        ws = [w for w in (warnings or []) if w["order_id"] == oid and w["service"] == svc
              and w["raised_at"] < t["onset"]]
        if ws:
            leads.append(t["onset"] - min(w["raised_at"] for w in ws))
    early_warning = {
        "delays": len(delay_truths),
        "predicted": len(leads),
        "predicted_pct": _pct(len(leads), len(delay_truths)),
        "mean_lead_s": round(mean(leads), 2) if leads else None,
        "warnings_total": len(warnings or []),
    }

    all_tp = sum(v["tp"] for v in per_type.values())
    all_fp = sum(v["fp"] for v in per_type.values())
    all_fn = sum(v["fn"] for v in per_type.values())

    return {
        "ground_truth_failures": len(truths),
        "incidents": total_incidents,
        "detection": {
            "precision_pct": _pct(all_tp, all_tp + all_fp),
            "recall_pct": _pct(all_tp, all_tp + all_fn),
            "per_type": per_type,
        },
        "root_cause_accuracy_pct": _pct(rc_correct, len(tp_keys)),
        "misdiagnosed": misdiagnosed,
        "mttd": _stats(mttd),
        "mttr": _stats(mttr),
        "auto_resolved_pct": _pct(resolved, total_incidents),
        "recoverable_recovered_pct": _pct(recovered, recoverable),
        "recoverable": recoverable,
        "recovered": recovered,
        "hard_failures_escalated_pct": _pct(escalated_hard, hard),
        "auto_actions": auto_actions,
        "false_auto_actions": len(false_auto),
        "false_auto_action_rate_pct": _pct(len(false_auto), auto_actions) if auto_actions else 0.0,
        "false_auto_details": false_auto,
        "diagnosed_by": diagnosed_by,
        "early_warning": early_warning,
        "llm_rule_agreement_pct": _pct(agree, compared),
    }
