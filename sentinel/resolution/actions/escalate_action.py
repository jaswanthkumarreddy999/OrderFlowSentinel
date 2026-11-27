# sentinel/resolution/actions/escalate_action.py
# Escalates unresolvable failures to the operator with a pre-filled diagnosis

from sentinel.telemetry.models import (
    DetectedFailure, RootCause, Resolution, ResolutionAction
)


async def execute(failure: DetectedFailure, root_cause: RootCause) -> Resolution:
    """
    Creates an escalation record with full diagnosis for the operator dashboard.
    No automated action is taken — the operator decides.
    """
    diagnosis = (
        f"ESCALATION REQUIRED\n"
        f"  Order     : {failure.order_id}\n"
        f"  Service   : {failure.service}\n"
        f"  Failure   : {failure.failure_type.value}\n"
        f"  Error     : {failure.error_msg}\n"
        f"  Root cause: {root_cause.cause}\n"
        f"  Evidence  : {root_cause.evidence}\n"
        f"  Confidence: {root_cause.confidence:.0%}\n"
        f"  Suggested : {root_cause.suggested_action.value}"
    )

    return Resolution(
        order_id=failure.order_id,
        action=ResolutionAction.ESCALATE,
        description=diagnosis,
        auto_applied=False,
        result="pending_operator_action"
    )
