# sentinel/detection/failure_detector.py
# Classifies each incoming event into a failure type

import time
from typing import Optional
from sentinel.telemetry.models import OrderEvent, DetectedFailure, FailureType
from simulator.config import SLA_THRESHOLDS


class FailureDetector:
    """
    Rule-based failure classifier.
    Inspects each event and returns a DetectedFailure if a failure is found.
    """

    def inspect(self, event: OrderEvent, order_events: list) -> Optional[DetectedFailure]:
        """
        Returns a DetectedFailure if this event represents a failure,
        or None if the event is healthy.
        """
        # --- API Error ---
        if event.event == "api_error":
            code = event.status_code or 0
            return DetectedFailure(
                order_id=event.order_id,
                failure_type=FailureType.API_ERROR,
                service=event.service,
                error_code=code,
                error_msg=event.error or f"HTTP {code}",
                timestamp=event.timestamp,
                onset_ts=event.timestamp,
                fixable=self._is_fixable_api_error(code)
            )

        # --- Order Rejection ---
        if event.event == "order_rejected":
            return DetectedFailure(
                order_id=event.order_id,
                failure_type=FailureType.REJECTION,
                service=event.service,
                error_msg=event.reason or "Order rejected",
                timestamp=event.timestamp,
                onset_ts=event.timestamp,
                fixable=event.fixable or self._is_fixable_rejection(event.reason or "")
            )

        # --- SLA Delay ---
        if event.event in ("order_forwarded", "stock_reserved",
                           "payment_charged", "order_activated"):
            delay = self._check_delay(event)
            if delay:
                return delay

        return None

    def _is_fixable_api_error(self, code: int) -> bool:
        # Transient errors are fixable; hard auth/client errors may not be
        return code in (429, 500, 502, 503, 504)

    def _is_fixable_rejection(self, reason: str) -> bool:
        reason_lower = reason.lower()
        fixable_keywords = ["address", "validation", "format", "normalise", "normalize"]
        return any(k in reason_lower for k in fixable_keywords)

    def _check_delay(self, event: OrderEvent) -> Optional[DetectedFailure]:
        threshold = SLA_THRESHOLDS.get(event.service)
        if threshold and event.elapsed_seconds and event.elapsed_seconds > threshold:
            return DetectedFailure(
                order_id=event.order_id,
                failure_type=FailureType.DELAY,
                service=event.service,
                error_msg=(
                    f"SLA breach: {event.service} took {event.elapsed_seconds:.1f}s "
                    f"(limit {threshold}s)"
                ),
                timestamp=event.timestamp,
                # The stage started (timestamp - elapsed) and breached its SLA
                # `threshold` seconds later — that's when the failure began.
                onset_ts=event.timestamp - event.elapsed_seconds + threshold,
                fixable=False
            )
        return None


# Singleton
detector = FailureDetector()
