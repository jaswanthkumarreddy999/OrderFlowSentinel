# sentinel/telemetry/collector.py
# Receives all events from services, stores them, triggers detection pipeline

from collections import defaultdict
from typing import List, Dict
import time
from sentinel.telemetry.models import OrderEvent


class TelemetryCollector:
    """
    In-memory store of all order events, keyed by order_id.
    In production this would be backed by a time-series DB or Redis Streams.
    """

    def __init__(self):
        # order_id -> list of events (chronological)
        self._events: Dict[str, List[OrderEvent]] = defaultdict(list)
        # All events flat, for dashboard feed
        self._all_events: List[OrderEvent] = []

    def record(self, event: OrderEvent):
        # Services send telemetry without waiting, so two services' events for the
        # same order can arrive slightly out of order: keep each order's list in
        # the order things happened (usually this is just an append)
        events = self._events[event.order_id]
        i = len(events)
        while i and events[i - 1].timestamp > event.timestamp:
            i -= 1
        events.insert(i, event)
        self._all_events.append(event)
        # Keep memory bounded — keep last 2000 events
        if len(self._all_events) > 2000:
            self._all_events = self._all_events[-2000:]

    def get_order_events(self, order_id: str) -> List[OrderEvent]:
        return self._events.get(order_id, [])

    def get_recent_events(self, limit: int = 50) -> List[OrderEvent]:
        return list(reversed(self._all_events[-limit:]))

    def get_all_order_ids(self) -> List[str]:
        return list(self._events.keys())

    def get_active_orders(self, window_seconds: int = 600) -> List[str]:
        """Orders that have had activity in the last N seconds."""
        cutoff = time.time() - window_seconds
        active = []
        for order_id, events in self._events.items():
            if events and events[-1].timestamp >= cutoff:
                active.append(order_id)
        return active

    def get_order_summary(self, order_id: str) -> dict:
        events = self.get_order_events(order_id)
        if not events:
            return {}
        return {
            "order_id":   order_id,
            "event_count": len(events),
            "first_seen":  events[0].timestamp,
            "last_seen":   events[-1].timestamp,
            "services_touched": list({e.service for e in events}),
            "has_error":   any(e.event in ("api_error", "order_rejected") for e in events),
            "latest_event": events[-1].event,
            # Did the order make it through activation (possibly after recovery)?
            "activated":   any(e.event == "order_activated" for e in events),
            # The gateway has returned a result for the order (pipeline finished)
            "completed":   any(e.event == "order_completed" for e in events),
        }


# Singleton instance shared across the app
collector = TelemetryCollector()
