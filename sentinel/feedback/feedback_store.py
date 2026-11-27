# sentinel/feedback/feedback_store.py
# Records resolution outcomes to track what works and improve future decisions

import time
from typing import List, Dict
from collections import defaultdict


class FeedbackStore:
    """
    Tracks outcomes of each resolution action.
    In production this feeds a reinforcement learning loop.
    """

    def __init__(self):
        self._records: List[dict] = []
        # action → {success: N, failure: N}
        self._stats: Dict[str, Dict[str, int]] = defaultdict(lambda: {"success": 0, "failure": 0})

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
