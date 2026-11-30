# sentinel/detection/stage_watcher.py
# Real-time stage watcher + learned baselines (predictive delay detection).
#
# Before: a delay was only detected when the slow stage *finished* and reported
# its elapsed time — seconds after the SLA was already breached, and never at
# all if the stage hung forever.
#
# Now every service reports when a stage starts. The watcher tracks each
# order's in-flight stage and:
#   1. PREDICTS a breach: the stage is running far longer than its learned
#      baseline (mean + 4σ of recent healthy runs) → early warning, before
#      the SLA is crossed, so an operator can act first.
#   2. DETECTS the breach the moment the SLA is crossed — even if the stage
#      never reports back (stuck order / stalled callback).
#
# Baselines are learned online from healthy completions (exponentially
# weighted mean and variance), so they adapt as normal behaviour drifts.

import math
import time
from typing import Dict, List, Optional

from sentinel.telemetry.models import DetectedFailure, FailureType, OrderEvent
from sentinel.config import SLA_THRESHOLDS

PIPELINE = ["oms", "inventory", "payment", "provisioning", "notification"]

# Events that end a stage's own work for that service
COMPLETION_EVENTS = {
    "oms":          {"order_forwarded", "api_error", "order_rejected"},
    "inventory":    {"stock_reserved", "api_error", "order_rejected"},
    "payment":      {"payment_charged", "api_error", "order_rejected"},
    "provisioning": {"order_activated", "api_error", "order_rejected"},
    "notification": {"notification_sent", "api_error"},
}


class StageBaseline:
    """Exponentially weighted mean/variance of a stage's own processing time."""

    ALPHA = 0.1          # weight of each new observation
    MIN_SAMPLES = 5

    def __init__(self, service: str):
        self.service = service
        self.mean = 0.0
        self.var = 0.0
        self.n = 0

    def observe(self, seconds: float):
        sla = SLA_THRESHOLDS.get(self.service, 10)
        if seconds is None or seconds < 0 or seconds >= sla:
            return              # only learn from healthy runs — don't learn the outage
        if self.n == 0:
            self.mean, self.var = seconds, 0.0
        else:
            diff = seconds - self.mean
            incr = self.ALPHA * diff
            self.mean += incr
            self.var = (1 - self.ALPHA) * (self.var + diff * incr)
        self.n += 1

    @property
    def std(self) -> float:
        return math.sqrt(max(self.var, 0.0))

    def warn_threshold(self) -> float:
        """
        When to raise an early warning. Learned: mean + 4σ, kept between 1 s
        and 60 % of the SLA so the warning always comes well before a breach.
        Until enough healthy runs are seen, warn at 50 % of the SLA.
        """
        sla = SLA_THRESHOLDS.get(self.service, 10)
        if self.n < self.MIN_SAMPLES:
            return 0.5 * sla
        return min(max(self.mean + 4 * self.std, 1.0), 0.6 * sla)

    def to_dict(self) -> dict:
        return {"service": self.service, "samples": self.n,
                "mean_s": round(self.mean, 3), "std_s": round(self.std, 3),
                "warn_at_s": round(self.warn_threshold(), 2),
                "sla_s": SLA_THRESHOLDS.get(self.service),
                "learned": self.n >= self.MIN_SAMPLES}


class StageWatcher:
    def __init__(self):
        self.baselines: Dict[str, StageBaseline] = {s: StageBaseline(s) for s in PIPELINE}
        self.warnings: List[dict] = []
        self._warned: set = set()       # (order_id, service, stage_start)
        self._breached: set = set()

    # ── learning ──────────────────────────────────────────────────────────
    def observe_event(self, event: OrderEvent):
        if event.service in self.baselines and event.elapsed_seconds is not None \
                and event.event in COMPLETION_EVENTS.get(event.service, set()):
            self.baselines[event.service].observe(event.elapsed_seconds)

    # ── in-flight stages ──────────────────────────────────────────────────
    @staticmethod
    def in_flight(events: List[OrderEvent]) -> Optional[tuple]:
        """
        The stage currently doing its OWN work for this order, as
        (service, started_at) — or None. A stage's own work ends when it
        completes, or when the next service in the pipeline starts.
        """
        latest_start: Dict[str, float] = {}
        ended: Dict[str, float] = {}
        for e in events:
            if e.event == "stage_started" and e.service in COMPLETION_EVENTS:
                latest_start[e.service] = e.timestamp
                idx = PIPELINE.index(e.service)
                if idx > 0:                       # downstream started → upstream handed off
                    prev = PIPELINE[idx - 1]
                    ended[prev] = max(ended.get(prev, 0), e.timestamp)
            elif e.event in COMPLETION_EVENTS.get(e.service, set()):
                ended[e.service] = max(ended.get(e.service, 0), e.timestamp)

        running = [(svc, t) for svc, t in latest_start.items() if ended.get(svc, 0) < t]
        if not running:
            return None
        return max(running, key=lambda st: st[1])   # the most recently started one

    def scan(self, orders: Dict[str, List[OrderEvent]], now: Optional[float] = None) -> List[DetectedFailure]:
        """Check every in-flight stage: raise early warnings, return SLA breaches."""
        now = now or time.time()
        breaches = []
        for order_id, events in orders.items():
            stage = self.in_flight(events)
            if not stage:
                continue
            service, started = stage
            elapsed = now - started
            sla = SLA_THRESHOLDS.get(service)
            if not sla:
                continue
            key = (order_id, service, started)
            base = self.baselines[service]

            if elapsed >= sla and key not in self._breached:
                self._breached.add(key)
                breaches.append(DetectedFailure(
                    order_id=order_id,
                    failure_type=FailureType.DELAY,
                    service=service,
                    error_msg=(f"SLA breach: {service} still processing after {elapsed:.1f}s "
                               f"(limit {sla}s) — detected while in flight"),
                    timestamp=now,
                    onset_ts=started + sla,
                    detected_at=now,
                    fixable=False,
                ))
            elif elapsed >= base.warn_threshold() and key not in self._warned and elapsed < sla:
                self._warned.add(key)
                self.warnings.append({
                    "order_id": order_id,
                    "service": service,
                    "raised_at": now,
                    "elapsed_s": round(elapsed, 2),
                    "warn_at_s": round(base.warn_threshold(), 2),
                    "sla_s": sla,
                    "breach_expected_at": started + sla,
                    "lead_time_s": round(started + sla - now, 2),
                    "baseline": base.to_dict(),
                    "message": (f"{service} has been running {elapsed:.1f}s; normal is "
                                f"{base.mean:.2f}s ± {base.std:.2f}s — SLA ({sla}s) breach likely in "
                                f"{started + sla - now:.1f}s"
                                if base.n >= base.MIN_SAMPLES else
                                f"{service} has been running {elapsed:.1f}s — over half its {sla}s SLA"),
                })
                if len(self.warnings) > 500:
                    self.warnings.pop(0)

        # keep the dedupe sets bounded
        for s in (self._warned, self._breached):
            if len(s) > 10000:
                s.clear()
        return breaches

    def reset(self):
        self.warnings.clear()
        self._warned.clear()
        self._breached.clear()


watcher = StageWatcher()
