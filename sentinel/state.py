# sentinel/state.py
# Sentinel's in-memory views, rebuilt from SQLite on start-up.
#
# One shared instance, `state`. The pipeline writes to it; the API reads from
# it. Kept in one place so a production version can swap it for a shared
# store (Redis, Postgres) without touching the pipeline or the routes.

import time
from typing import Dict, List


class SentinelState:
    HANDLED_LIMIT = 5000
    RECENT_LIMIT = 500
    INCIDENT_LIMIT = 5000

    def __init__(self):
        self.failures: List[dict] = []
        self.root_causes: List[dict] = []
        self.resolutions: List[dict] = []
        self.incidents: List[dict] = []         # failure + diagnosis + policy + resolution (+ operator)
        self.in_flight: Dict[str, List[dict]] = {}   # order_id → incidents still being handled
        self.order_data: Dict[str, dict] = {}   # order_id → customer, product, quantity, address
        # Each distinct failure is handled once: key = (order_id, service, failure_type)
        self.handled: Dict[tuple, bool] = {}
        self.metrics = {"total_orders": 0, "total_failures": 0, "auto_resolved": 0,
                        "escalated": 0, "start_time": time.time()}

    # ── helpers ──────────────────────────────────────────────────────────────
    @staticmethod
    def push(lst: list, item, limit: int):
        lst.append(item)
        if len(lst) > limit:
            lst.pop(0)

    def mark_handled(self, key: tuple):
        self.handled[key] = True
        if len(self.handled) > self.HANDLED_LIMIT:
            self.handled.pop(next(iter(self.handled)))

    def incidents_for(self, order_id: str) -> List[dict]:
        """Finished and still-running incidents for one order."""
        done = [i for i in self.incidents if i["failure"]["order_id"] == order_id]
        return done + list(self.in_flight.get(order_id, []))

    def clear(self):
        """Forget everything (the audit trail lives in storage and is kept)."""
        self.__init__()

    def drop_order(self, order_id: str) -> int:
        """Remove one order's records; returns how many failures were removed."""
        removed = sum(1 for f in self.failures if f.get("order_id") == order_id)
        self.failures = [f for f in self.failures if f.get("order_id") != order_id]
        self.root_causes = [r for r in self.root_causes if r.get("order_id") != order_id]
        self.resolutions = [r for r in self.resolutions if r.get("order_id") != order_id]
        self.incidents = [i for i in self.incidents if i["failure"].get("order_id") != order_id]
        self.in_flight.pop(order_id, None)
        self.order_data.pop(order_id, None)
        self.metrics["total_failures"] = max(0, self.metrics["total_failures"] - removed)
        return removed


state = SentinelState()
