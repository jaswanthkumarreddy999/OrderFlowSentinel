# tests/test_recovery.py
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from sentinel.resolution.actions.retry_action import response_failed
from sentinel.telemetry.models import DetectedFailure, FailureType
from sentinel.detection.failure_detector import FailureDetector
from sentinel.telemetry.models import OrderEvent
from simulator.services.common import FaultState


def test_http_error_is_failure():
    assert response_failed(503, {"detail": "x"})[0] is True


def test_error_in_200_body_is_failure():
    # Services return HTTP 200 with the real error in the body — a retry
    # against a still-broken service must NOT count as a success
    assert response_failed(200, {"status_code": 504, "detail": "Gateway Timeout"})[0] is True
    assert response_failed(200, {"status": "rejected", "reason": "x"})[0] is True
    assert response_failed(200, {"status": "timeout"})[0] is True


def test_ok_body_is_success():
    assert response_failed(200, {"status": "ok", "downstream": {}})[0] is False


def test_fault_rate_persistent_and_off():
    f = FaultState()
    f.set({"type": "504"})
    assert all(f.fires("504") for _ in range(20))
    assert not f.fires("500")
    f.set({"type": None})
    assert not f.fires("504")


def test_fault_rate_flaky_is_reproducible():
    a, b = FaultState(), FaultState()
    a.set({"type": "504", "rate": 0.5, "seed": 7})
    b.set({"type": "504", "rate": 0.5, "seed": 7})
    seq_a = [a.fires("504") for _ in range(50)]
    seq_b = [b.fires("504") for _ in range(50)]
    assert seq_a == seq_b
    assert 10 < sum(seq_a) < 40


def test_delay_onset_is_when_sla_was_crossed():
    ev = OrderEvent(order_id="o", service="payment", event="payment_charged",
                    timestamp=1000.0, elapsed_seconds=13.0)
    f = FailureDetector().inspect(ev, [])
    assert f.failure_type == FailureType.DELAY
    # stage began at 987, payment SLA is 8s → breached at 995
    assert f.onset_ts == 995.0


def test_provisioning_delay_detected():
    ev = OrderEvent(order_id="o", service="provisioning", event="order_activated",
                    timestamp=1000.0, elapsed_seconds=15.0)
    assert FailureDetector().inspect(ev, []).failure_type == FailureType.DELAY
