# sentinel/resolution/actions/token_refresh_action.py
# Auth failure (401/403) recovery: fetch a fresh service access token from the
# identity provider, then retry the call with it (idempotency key preserved).

import httpx
from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction
from sentinel.resolution.actions.retry_action import (
    URL_MAP, call_with_backoff, get_idempotency_key, clear_idempotency_key
)
from simulator.config import SERVICE_URLS


async def _fresh_token(service: str) -> str:
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.post(f"{SERVICE_URLS[service]}/auth/token")
        r.raise_for_status()
        return r.json()["access_token"]


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    service = failure.service
    url = URL_MAP.get(service)
    if not url:
        return Resolution(order_id=failure.order_id, action=ResolutionAction.ESCALATE,
                          description=f"Token refresh not possible — unknown service '{service}'.",
                          auto_applied=False, success=False, result="no_endpoint — escalated")
    try:
        token = await _fresh_token(service)
    except Exception as e:
        return Resolution(
            order_id=failure.order_id, action=ResolutionAction.ESCALATE,
            description=(f"Auth failure on {service}, and a fresh token could not be obtained "
                         f"({type(e).__name__}). Escalating — check the identity provider / credentials."),
            auto_applied=True, success=False, result="token_unavailable — escalated")

    idem_key = get_idempotency_key(failure.order_id, service)
    ok, attempts, last_error = await call_with_backoff(
        url, order_data, idem_key, failure.order_id, max_attempts=2,
        extra_headers={"Authorization": f"Bearer {token}"})

    if ok:
        clear_idempotency_key(failure.order_id, service)
        return Resolution(
            order_id=failure.order_id, action=ResolutionAction.TOKEN_REFRESH,
            description=(f"HTTP {failure.error_code} from {service}: access token expired. "
                         f"Fetched a fresh token from the identity provider and retried — "
                         f"SUCCEEDED on attempt {attempts}. Idempotency-Key: {idem_key}"),
            auto_applied=True, success=True, result=f"success after token refresh (attempt {attempts})")

    return Resolution(
        order_id=failure.order_id, action=ResolutionAction.TOKEN_REFRESH,
        description=(f"Token refreshed but {service} still rejected the call after {attempts} attempts "
                     f"({last_error}). Escalating — the service account may lack permission."),
        auto_applied=True, success=False, result="token_refresh_failed — escalated")
