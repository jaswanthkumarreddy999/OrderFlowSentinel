# tests/test_root_cause_agent.py
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from sentinel.telemetry.models import DetectedFailure, FailureType, ResolutionAction
from sentinel.analysis.root_cause_agent import RootCauseAgent

agent = RootCauseAgent()


def make_failure(**kwargs):
    defaults = {
        "order_id": "ORD-TEST",
        "failure_type": FailureType.API_ERROR,
        "service": "payment",
        "fixable": True
    }
    return DetectedFailure(**{**defaults, **kwargs})


def test_504_suggests_retry():
    f = make_failure(error_code=504, error_msg="Gateway Timeout")
    rc = agent.analyse(f)
    assert rc.suggested_action == ResolutionAction.RETRY
    assert rc.confidence > 0.8
    assert "timeout" in rc.cause.lower()


def test_429_suggests_reroute():
    f = make_failure(error_code=429, error_msg="Rate limit exceeded")
    rc = agent.analyse(f)
    assert rc.suggested_action == ResolutionAction.REROUTE
    assert rc.confidence > 0.9


def test_address_rejection_suggests_enrich():
    f = make_failure(
        failure_type=FailureType.REJECTION,
        error_msg="Address validation failed: bad format"
    )
    rc = agent.analyse(f)
    assert rc.suggested_action == ResolutionAction.ENRICH_RESUBMIT
    assert "address" in rc.cause.lower()


def test_credit_rejection_suggests_escalate():
    f = make_failure(
        failure_type=FailureType.REJECTION,
        error_msg="Credit limit exceeded: $900 > $500"
    )
    rc = agent.analyse(f)
    assert rc.suggested_action == ResolutionAction.ESCALATE


def test_delay_suggests_escalate():
    f = make_failure(
        failure_type=FailureType.DELAY,
        error_msg="SLA breach: oms took 10.0s (limit 3s)"
    )
    rc = agent.analyse(f)
    assert rc.suggested_action == ResolutionAction.ESCALATE


if __name__ == "__main__":
    test_504_suggests_retry()
    test_429_suggests_reroute()
    test_address_rejection_suggests_enrich()
    test_credit_rejection_suggests_escalate()
    test_delay_suggests_escalate()
    print("✓ All root cause agent tests passed!")
