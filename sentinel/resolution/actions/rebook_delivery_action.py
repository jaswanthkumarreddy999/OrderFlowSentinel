# sentinel/resolution/actions/rebook_delivery_action.py
# The courier cannot collect the order by the promised date. What a good
# operator does: keep the sale. Book the earliest courier pickup within a few
# days, tell the customer the new delivery date, and inform field operations.
# Only if nothing can collect it within MAX_DAYS_LATE is the order undone
# (refund, release stock, cancel), and that refund follows its own limits.

import httpx

from sentinel import notify
from sentinel.config import SERVICE_URLS
from sentinel.resolution.actions import cancel_refund_action
from sentinel.resolution.actions.retry_action import call_with_backoff, get_idempotency_key
from sentinel.resolution.autonomy import INFORM
from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction

MAX_DAYS_LATE = 3        # a customer would rather wait this long than lose the order


async def courier_slots(base: str) -> list:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            return (await client.get(f"{base}/courier-slots")).json().get("open", [])
    except Exception:
        return []


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    oid, base = failure.order_id, SERVICE_URLS.get(failure.service, SERVICE_URLS["provisioning"])
    soon = [s for s in await courier_slots(base) if s.get("days_late", 99) <= MAX_DAYS_LATE]
    if soon:
        slot = min(soon, key=lambda s: s["days_late"])
        ok, _, err = await call_with_backoff(
            f"{base}/activate", order_data, get_idempotency_key(oid, failure.service), oid,
            max_attempts=2, extra_headers={"X-Courier-Pickup": slot["pickup"]})
        if ok:
            late = f"{slot['days_late']} day{'s' if slot['days_late'] > 1 else ''}"
            ids = [await notify.tell_customer(
                       oid, f"Good news about order {oid}: our courier couldn't collect it on the "
                            f"planned day, so we booked the next pickup ({slot['pickup']}). It "
                            f"will arrive about {late} later than promised. Sorry for the wait. "
                            f"No action is needed from you.", order_data),
                   notify.inform(
                       "field_ops", oid, "Delivery rebooked by Sentinel",
                       f"Order {oid}: {failure.error_msg}. Booked the next courier pickup "
                       f"({slot['pickup']}, {late} late) and told the customer. No action needed.")]
            return Resolution(
                order_id=oid, action=ResolutionAction.REBOOK_DELIVERY,
                description=(f"Cannot ship on the promised date: {failure.error_msg}\n"
                             f"  Booked the next courier pickup ({slot['pickup']}, {late} late), "
                             f"so the order still completes. Customer told the new date; field "
                             f"operations informed. No refund needed."),
                auto_applied=True, success=True, level=INFORM,
                result=f"rebooked for {slot['pickup']} ({late} late)", notifications=ids)
        why = f"booking the {slot['pickup']} pickup failed ({err})"
    else:
        why = f"no courier can collect it within {MAX_DAYS_LATE} days"

    # Last resort: the order cannot be delivered in a reasonable time
    res = await cancel_refund_action.execute(failure, order_data)
    res.description = (f"Tried to rebook the delivery first: {why}.\n" + res.description)
    return res
