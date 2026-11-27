# tests/test_failure_detector.py
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from sentinel.telemetry.models import OrderEvent, FailureType
from sentinel.detection.failure_detector import FailureDetector

detector = FailureDetector()


def make_event(**kwargs):
    defaults = {"order_id": "ORD-TEST", "service": "payment", "event": "api_error"}
    return OrderEvent(**{**defaults, **kwargs})


def test_detects_api_504():
    event = make_event(status_code=504, error="Gateway Timeout")
    result = detector.inspect(event, [])
    assert result is not None
    assert result.failure_type == FailureType.API_ERROR
    assert result.error_code == 504
    assert result.fixable is True


def test_detects_api_429():
    event = make_event(status_code=429, error="Rate limit exceeded")
    result = detector.inspect(event, [])
    assert result is not None
    assert result.failure_type == FailureType.API_ERROR
    assert result.fixable is True


def test_detects_rejection():
    event = make_event(event="order_rejected", reason="Address validation failed")
    result = detector.inspect(event, [])
    assert result is not None
    assert result.failure_type == FailureType.REJECTION
    assert result.fixable is True  # address is fixable


def test_detects_credit_rejection():
    event = make_event(event="order_rejected", reason="Credit limit exceeded: $500")
    result = detector.inspect(event, [])
    assert result is not None
    assert result.failure_type == FailureType.REJECTION
    assert result.fixable is False  # credit is NOT auto-fixable


def test_healthy_event_returns_none():
    event = make_event(event="order_activated", service="provisioning")
    result = detector.inspect(event, [])
    assert result is None


def test_detects_sla_delay():
    event = make_event(
        event="order_forwarded",
        service="oms",
        elapsed_seconds=10.0  # OMS SLA is 3s
    )
    result = detector.inspect(event, [])
    assert result is not None
    assert result.failure_type == FailureType.DELAY


if __name__ == "__main__":
    test_detects_api_504()
    test_detects_api_429()
    test_detects_rejection()
    test_detects_credit_rejection()
    test_healthy_event_returns_none()
    test_detects_sla_delay()
    print("✓ All failure detector tests passed!")
