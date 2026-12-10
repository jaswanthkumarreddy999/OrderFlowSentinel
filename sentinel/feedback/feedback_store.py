# sentinel/feedback/feedback_store.py
# Records resolution outcomes, and LEARNS from them.
#
# The learning loop: for fixes that only work when the other service is healthy
# (retry, reroute, token refresh), Sentinel tracks every automatic attempt per
# error signature (service + failure type + error code). When the same fix has
# just failed LEARN_STREAK times in a row for the same error, Sentinel stops
# running it automatically: the next orders go straight to a person's YES/NO
# question instead of each wasting seconds on retries that will not work, and
# the operations lead is told once. It runs the fix automatically again as soon
# as a person-approved try succeeds, or once the failures are older than
# LEARN_WINDOW_S.

import time
from typing import Dict, List, Optional
from collections import defaultdict

# Fixes whose failure says "the other service is unhealthy", not "this order is bad"
LEARNS = {"retry", "reroute", "token_refresh"}
LEARN_STREAK = 3          # this many failures in a row of one fix for one error → stop
LEARN_WINDOW_S = 1800     # only attempts from the last 30 minutes count


class FeedbackStore:
    """
    Tracks outcomes of each resolution action.
    In production this feeds a reinforcement learning loop.
    """

    def __init__(self):
        self._records: List[dict] = []
        # action → {success: N, failure: N}
        self._stats: Dict[str, Dict[str, int]] = defaultdict(lambda: {"success": 0, "failure": 0})
        # (service, failure_type, error_code, action) → [(timestamp, success, order_id, by)]
        self._attempts: Dict[tuple, List[tuple]] = defaultdict(list)

    def record(self, order_id: str, action: str, result: str, failure_type: str,
               success: bool):
        self._records.append({
            "order_id":    order_id,
            "action":      action,
            "result":      result,
            "failure_type": failure_type,
            "success":     success,
            "timestamp":   time.time()
        })
        key = "success" if success else "failure"
        self._stats[action][key] += 1

    # ── learning ─────────────────────────────────────────────────────────────
    @staticmethod
    def _key(service, failure_type, error_code, action) -> tuple:
        return (service, getattr(failure_type, "value", failure_type), error_code,
                getattr(action, "value", action))

    def record_attempt(self, service, failure_type, error_code, action, success: bool,
                       order_id: str, by: str = "sentinel", ts: float = None) -> Optional[dict]:
        """Record one try of a learnable fix. Returns the new stop if this try caused one."""
        key = self._key(service, failure_type, error_code, action)
        if key[3] not in LEARNS:
            return None
        before = self.demoted(*key, now=ts)
        self._attempts[key].append((ts or time.time(), bool(success), order_id, by))
        del self._attempts[key][:-50]
        after = self.demoted(*key, now=ts)
        return after if after and not before else None

    def demoted(self, service, failure_type, error_code, action, now: float = None) -> Optional[dict]:
        """If Sentinel has learned that this fix does not work for this error right now,
        say why; otherwise None."""
        key = self._key(service, failure_type, error_code, action)
        now = now or time.time()
        recent = [a for a in self._attempts.get(key, []) if now - a[0] <= LEARN_WINDOW_S]
        streak = []
        for a in reversed(recent):
            if a[1]:
                break
            streak.append(a)
        if len(streak) < LEARN_STREAK:
            return None
        svc, ft, code, act = key
        what = f"{svc} {code}" if code else f"{svc} {ft}"
        orders = [a[2] for a in reversed(streak[:LEARN_STREAK])]
        return {
            "service": svc, "failure_type": ft, "error_code": code, "action": act,
            "failures": len(streak), "orders": orders, "since": streak[-1][0],
            "until": streak[0][0] + LEARN_WINDOW_S,
            "reason": (f"It learned from outcomes that {act} failed for the last {len(streak)} "
                       f"orders with this same error ({what}), so it stopped running {act} "
                       f"automatically"),
        }

    def learning(self, now: float = None) -> List[dict]:
        """What Sentinel has learned, per error signature and fix, for the dashboard."""
        now = now or time.time()
        out = []
        for key, atts in self._attempts.items():
            recent = [a for a in atts if now - a[0] <= LEARN_WINDOW_S]
            if not recent:
                continue
            ok = sum(1 for a in recent if a[1])
            out.append({"service": key[0], "failure_type": key[1], "error_code": key[2],
                        "action": key[3], "attempts": len(recent), "succeeded": ok,
                        "success_rate": round(ok / len(recent), 2),
                        "last_at": recent[-1][0], "stopped": self.demoted(*key, now=now)})
        return sorted(out, key=lambda r: (r["stopped"] is None, -r["last_at"]))

    def clear(self):
        self._records.clear()
        self._stats.clear()
        self._attempts.clear()

    def get_stats(self) -> dict:
        out = {}
        for action, counts in self._stats.items():
            total = counts["success"] + counts["failure"]
            rate = counts["success"] / total if total > 0 else 0.0
            out[action] = {
                **counts,
                "total": total,
                "success_rate": round(rate, 2)
            }
        return out

    def get_recent(self, limit: int = 20) -> List[dict]:
        return list(reversed(self._records[-limit:]))

    def total_resolved(self) -> int:
        return sum(1 for r in self._records if r["success"])

    def total_escalated(self) -> int:
        return sum(1 for r in self._records if r["action"] == "escalate")


# Singleton
feedback_store = FeedbackStore()
