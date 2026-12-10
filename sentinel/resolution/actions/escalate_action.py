# sentinel/resolution/actions/escalate_action.py
# When Sentinel cannot or may not finish a fix on its own, it does not leave an
# open-ended "action required" note. It asks the right person ONE clear question
# — what happened, what it recommends, reply YES or NO, and what it will do if
# nobody answers — and tells the customer what is going on.

from typing import Optional

from sentinel import notify
from sentinel.config import SERVICE_URLS
from sentinel.feedback.feedback_store import feedback_store
from sentinel.incidents import close_waiting
from sentinel.resolution.actions.retry_action import URL_MAP, call_with_backoff, get_idempotency_key
from sentinel.resolution.autonomy import ASK
from sentinel.telemetry.models import (
    DetectedFailure, FailureType, Resolution, ResolutionAction, RootCause,
)


def role_for(failure: DetectedFailure) -> str:
    """Who would own this decision in a real operations team."""
    if failure.failure_type == FailureType.API_ERROR:
        return "on_call"
    return {"payment": "finance", "inventory": "warehouse", "provisioning": "field_ops",
            "oms": "order_desk"}.get(failure.service, "ops_lead")



def _braces(text: str) -> str:
    """Make text safe to put inside a str.format template."""
    return text.replace("{", "(").replace("}", ")")

async def execute(failure: DetectedFailure, root_cause: Optional[RootCause] = None,
                  order_data: Optional[dict] = None, why: str = "") -> Resolution:
    oid, svc = failure.order_id, failure.service
    od = order_data or {"order_id": oid}
    cause = root_cause.cause if root_cause else (failure.error_msg or "unknown failure")
    url = URL_MAP.get(svc) or f"{SERVICE_URLS.get(svc, '')}"

    async def try_again():
        ok, _, err = await call_with_backoff(url, od, get_idempotency_key(oid, svc), oid,
                                             max_attempts=1)
        if root_cause:       # an approved try teaches Sentinel whether the fix works again
            feedback_store.record_attempt(svc, failure.failure_type, failure.error_code,
                                          root_cause.suggested_action, ok, oid, by="person")
        close_waiting(oid, ok, "fixed on the approved retry" if ok else f"retry failed: {err}",
                      "a person approved one more try")
        if ok:
            return "the step went through"
        await notify.tell_customer(oid, f"Your order {oid} is delayed while we fix a problem. "
                                        f"We will update you. No action is needed from you.", od)
        return f"still failing: {err}; customer told"

    async def hold():
        await notify.tell_customer(oid, f"Your order {oid} is delayed while our team looks into a "
                                        f"problem. We will update you. No action is needed from you.",
                                   od)
        close_waiting(oid, False, "kept on hold; customer told", "kept on hold")
        return "kept on hold; customer told"

    why = why.strip().rstrip(".")
    why = why[:1].lower() + why[1:]
    if root_cause and root_cause.suggested_action == ResolutionAction.ESCALATE:
        advice = ("fix the cause first, then answer YES so Sentinel sends the order through again; "
                  "Sentinel has no safe automatic fix for this error")
    elif root_cause:
        advice = f"{root_cause.suggested_action.value} ({root_cause.confidence:.0%} sure)"
    else:
        advice = "try once more"
    outage = failure.failure_type == FailureType.API_ERROR
    ids = [notify.ask(
        role_for(failure), oid, f"Decision needed: order {oid} at {svc}",
        what_happened=(f"{failure.error_msg or 'The order failed'} Diagnosis: {cause}"
                       + (f" Sentinel stopped because {why}." if why else "")),
        recommendation=advice,
        yes=(f"let Sentinel try the {svc} step once more now", try_again),
        no=("keep the order on hold and tell the customer it is delayed", hold),
        default="NO",
        # One problem, one question: later orders with the same error at the same
        # service join it. A rejection's reason differs per order (its address, its
        # stock), so each order's own reason is listed in the question.
        group=(("outage" if outage else "rejection", role_for(failure), svc,
                failure.error_code, root_cause.suggested_action.value if root_cause else None)),
        group_title=(f"Decision needed: {{n}} orders on hold at {svc} ("
                     + _braces(failure.error_msg or "an error") + ")" if outage
                     else f"Decision needed: {{n}} orders rejected at {svc}"),
        group_what_happened=(None if outage else
                             f"{svc.capitalize()} rejected these orders and Sentinel has no safe "
                             f"automatic fix left for them. Each order's reason is listed below."),
        detail=None if outage else (failure.error_msg or "rejected"))]
    return Resolution(
        order_id=oid, action=ResolutionAction.ESCALATE,
        description=(f"Needs a decision: {failure.error_msg}\n"
                     f"  Cause: {cause}\n"
                     + (f"  Why Sentinel stopped: {why}\n" if why else "")
                     + f"  Asked the {notify.ROLES[role_for(failure)].lower()} one YES/NO question; "
                       f"no answer in time → the order is kept on hold and the customer is told."),
        auto_applied=False, success=False, level=ASK,
        result="waiting for a YES/NO answer", notifications=ids)
