# sentinel/resolution/actions/alternate_source_action.py
# Out of stock at one warehouse → reserve the item at another warehouse.
#
# Safe to run automatically: nothing has been charged yet (inventory runs
# before payment), a reservation is reversible, and the order keeps the same
# idempotency key, so the payment step that follows still charges only once.
# If no other warehouse has the item, the order goes to a human (backorder,
# substitute or cancel is a business decision).

from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction
from sentinel.resolution.actions.retry_action import call_with_backoff, get_idempotency_key
from simulator.config import SERVICE_URLS

# Warehouses Sentinel may source from, in order of preference
ALTERNATE_WAREHOUSES = {
    "inventory": [("Pune warehouse", f"{SERVICE_URLS['inventory_fallback']}/check")],
}


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    options = ALTERNATE_WAREHOUSES.get(failure.service, [])
    tried = []
    for name, url in options:
        ok, _, last_error = await call_with_backoff(
            url, order_data, get_idempotency_key(failure.order_id, failure.service),
            failure.order_id, max_attempts=1,
            extra_headers={"X-Alternate-Source": "1"},
        )
        if ok:
            return Resolution(
                order_id=failure.order_id,
                action=ResolutionAction.ALTERNATE_SOURCE,
                description=(
                    f"Out of stock where the order landed: {failure.error_msg}\n"
                    f"  Checked other warehouses and reserved the item at the {name}.\n"
                    f"  The order continues to payment from there; the customer is not "
                    f"charged twice (same idempotency key)."
                ),
                auto_applied=True,
                success=True,
                result=f"reserved at {name}",
            )
        tried.append(f"{name}: {last_error or 'unavailable'}")

    return Resolution(
        order_id=failure.order_id,
        action=ResolutionAction.ESCALATE,
        description=(
            f"Out of stock: {failure.error_msg}\n"
            f"  No other warehouse could supply it ({'; '.join(tried) or 'none configured'}).\n"
            f"  ACTION REQUIRED: offer a backorder, a substitute, or cancel and refund."
        ),
        auto_applied=True,
        success=False,
        result="no_stock_anywhere — escalated",
    )
