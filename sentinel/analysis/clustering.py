# sentinel/analysis/clustering.py
# Correlate failures into incidents.
#
# When a payment gateway goes down, 40 orders fail the same way within a
# minute. Showing 40 separate alerts buries the signal. Failures that share
# a signature (service + failure type + error code + normalised message)
# and occur close together are grouped into one incident, with its blast
# radius (orders affected), duration, and whether it is still active.

import re
import time
from typing import List

ACTIVE_WINDOW_S = 90      # an incident is "active" if it failed within this window
GAP_S = 300               # failures further apart than this start a new incident


def signature(failure: dict) -> tuple:
    msg = (failure.get("error_msg") or "").lower()
    msg = re.sub(r"'[^']*'", "'…'", msg)          # addresses, ids
    msg = re.sub(r"[\d.,$₹]+", "#", msg)           # numbers, amounts, timings
    return (failure.get("service"), failure.get("failure_type"), failure.get("error_code"), msg[:80])


def cluster(failures: List[dict], now: float = None) -> List[dict]:
    """Group failure records (oldest → newest) into incidents, newest first."""
    now = now or time.time()
    open_by_sig = {}
    incidents = []
    for f in sorted(failures, key=lambda f: f.get("detected_at") or f.get("timestamp") or 0):
        ts = f.get("detected_at") or f.get("timestamp") or now
        sig = signature(f)
        inc = open_by_sig.get(sig)
        if inc is None or ts - inc["last_seen"] > GAP_S:
            inc = {
                "id": f"INC-{len(incidents) + 1:03d}",
                "service": f.get("service"),
                "failure_type": f.get("failure_type"),
                "error_code": f.get("error_code"),
                "summary": f.get("error_msg"),
                "first_seen": ts,
                "last_seen": ts,
                "orders": [],
                "recovered": 0,
                "unrecovered": 0,
                "pending": 0,
            }
            incidents.append(inc)
            open_by_sig[sig] = inc
        inc["last_seen"] = ts
        if f.get("order_id") not in inc["orders"]:
            inc["orders"].append(f.get("order_id"))
        rec = f.get("recovered")
        inc["pending" if rec is None else "recovered" if rec else "unrecovered"] += 1

    for inc in incidents:
        inc["order_count"] = len(inc["orders"])
        inc["orders"] = inc["orders"][-10:]           # sample for display
        inc["duration_s"] = round(inc["last_seen"] - inc["first_seen"], 1)
        inc["active"] = now - inc["last_seen"] <= ACTIVE_WINDOW_S
        inc["severity"] = ("critical" if inc["order_count"] >= 5 and inc["unrecovered"] else
                           "high" if inc["unrecovered"] else
                           "medium" if inc["order_count"] >= 3 else "low")
    return list(reversed(incidents))
