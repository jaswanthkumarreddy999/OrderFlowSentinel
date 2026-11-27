# sentinel/resolution/actions/reroute_action.py
# Throttle + re-route: after a short cooldown, send the request to a
# fallback instance of the rate-limited service instead of the primary.

import asyncio
from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction
from sentinel.resolution.actions.retry_action import (
    call_with_backoff, get_idempotency_key, clear_idempotency_key
)
from simulator.config import SERVICE_URLS

# service → fallback endpoint
FALLBACK_ROUTES = {
    "inventory": f"{SERVICE_URLS['inventory_fallback']}/check",
}

COOLDOWN_SECONDS = 1.0


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    service = failure.service
    url = FALLBACK_ROUTES.get(service)
    if not url:
        return Resolution(
            order_id=failure.order_id,
            action=ResolutionAction.ESCALATE,
            description=(
                f"Rate limit on {service}, but no fallback route is configured. "
                f"Escalating to operator."
            ),
            auto_applied=False,
            success=False,
            result="no_fallback — escalated"
        )

    # Throttle: back off before sending more traffic
    await asyncio.sleep(COOLDOWN_SECONDS)

    idem_key = get_idempotency_key(failure.order_id, service)
    ok, attempts, last_error = await call_with_backoff(
        url, order_data, idem_key, failure.order_id, max_attempts=2,
        extra_headers={"X-Rerouted-From": service},
    )

    if ok:
        clear_idempotency_key(failure.order_id, service)
        return Resolution(
            order_id=failure.order_id,
            action=ResolutionAction.REROUTE,
            description=(
                f"Rate limit (HTTP 429) on {service}. Throttled {COOLDOWN_SECONDS:.0f}s, "
                f"then re-routed to fallback {url} — SUCCEEDED on attempt {attempts}. "
                f"Idempotency-Key: {idem_key}"
            ),
            auto_applied=True,
            success=True,
            result=f"success via fallback (attempt {attempts})"
        )

    return Resolution(
        order_id=failure.order_id,
        action=ResolutionAction.REROUTE,
        description=(
            f"Re-route of {service} to fallback {url} failed after {attempts} attempts. "
            f"Last error: {last_error or 'unknown'}. Escalating to operator."
        ),
        auto_applied=True,
        success=False,
        result="reroute_failed — escalated"
    )
