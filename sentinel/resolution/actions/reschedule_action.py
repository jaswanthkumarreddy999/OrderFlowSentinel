# sentinel/resolution/actions/reschedule_action.py
# No field engineer for the booked installation slot → rebook the earliest
# slot that has an engineer, and tell the customer.
#
# Automatic only within a bounded window (MAX_HOURS): moving an appointment
# by a day is routine; anything later is the customer's call, so it goes to
# an operator who can phone them.

import httpx
from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction
from sentinel.resolution.actions.retry_action import call_with_backoff, get_idempotency_key
from sentinel.config import SERVICE_URLS
from sentinel import notify

MAX_HOURS = 48


def _escalate(failure: DetectedFailure, why: str, result: str) -> Resolution:
    return Resolution(
        order_id=failure.order_id, action=ResolutionAction.ESCALATE,
        description=(f"No engineer for the booked slot: {failure.error_msg}\n"
                     f"  {why}\n"
                     f"  ACTION REQUIRED: call the customer to agree a new installation date."),
        auto_applied=True, success=False, result=result)


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    base = SERVICE_URLS.get(failure.service)
    if not base:
        return _escalate(failure, "No scheduling system is known for this service.", "no_calendar — escalated")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            cal = (await client.get(f"{base}/slots")).json()
    except Exception as e:
        return _escalate(failure, f"Could not read the engineer calendar ({type(e).__name__}).",
                         "calendar_unavailable — escalated")

    soon = [s for s in cal.get("open", []) if s.get("hours_ahead", 1e9) <= MAX_HOURS]
    if not soon:
        return _escalate(failure, f"No engineer is free within {MAX_HOURS} hours.", "no_slot_soon — escalated")
    slot = min(soon, key=lambda s: s["hours_ahead"])

    ok, _, last_error = await call_with_backoff(
        f"{base}/activate", order_data, get_idempotency_key(failure.order_id, failure.service),
        failure.order_id, max_attempts=2, extra_headers={"X-Install-Slot": slot["slot"]},
    )
    if not ok:
        return _escalate(failure, f"Rebooking for {slot['slot']} failed: {last_error}.",
                         "rebook_failed — escalated")
    booked = cal.get("booked", "booked slot")
    told = await notify.tell_customer(failure.order_id, (
        f"Your installation slot for order {failure.order_id} is updated: no engineer "
        f"was free for {booked}, so we booked {slot['slot']}. Nothing to do; "
        f"if this time does not suit you, please contact us."), order_data)
    return Resolution(
        order_id=failure.order_id, action=ResolutionAction.RESCHEDULE,
        description=(f"No engineer for the booked slot ({booked}).\n"
                     f"  Rebooked the earliest slot with a free engineer: {slot['slot']} "
                     f"({slot['hours_ahead']} h from now, within the {MAX_HOURS} h policy).\n"
                     f"  The order is activated and the customer was sent the new time."),
        auto_applied=True, success=True, result=f"rebooked for {slot['slot']}",
        notifications=[told])
