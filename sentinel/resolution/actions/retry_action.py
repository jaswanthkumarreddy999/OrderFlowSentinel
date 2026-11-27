# sentinel/resolution/actions/retry_action.py
# Retries the failed service call with exponential back-off.
# Uses idempotency keys to prevent duplicate processing (e.g. double-charging).

import asyncio, httpx, uuid
from typing import Optional, Tuple
from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction
from simulator.config import SERVICE_URLS

# ── Idempotency store ──────────────────────────────────────────────────────────
# Maps order_id+service → idempotency_key
# Same key is reused on retries so the downstream service can deduplicate
_idempotency_keys: dict = {}

# Endpoint Sentinel calls to retry each service
URL_MAP = {
    "oms":          f"{SERVICE_URLS['oms']}/order",
    "inventory":    f"{SERVICE_URLS['inventory']}/check",
    "payment":      f"{SERVICE_URLS['payment']}/charge",
    "provisioning": f"{SERVICE_URLS['provisioning']}/activate",
    "notification": f"{SERVICE_URLS['notification']}/send",
}

MAX_ATTEMPTS = 3


def get_idempotency_key(order_id: str, service: str) -> str:
    """
    Returns the same idempotency key for every retry of the same
    order+service combination.  A new key is only generated the
    very first time an order is retried on a given service.
    """
    slot = f"{order_id}::{service}"
    if slot not in _idempotency_keys:
        _idempotency_keys[slot] = f"idem-{uuid.uuid4().hex[:16]}"
    return _idempotency_keys[slot]


def clear_idempotency_key(order_id: str, service: str):
    """Call this after a confirmed success so the slot can be reused."""
    slot = f"{order_id}::{service}"
    _idempotency_keys.pop(slot, None)


def response_failed(http_status: int, body) -> Tuple[bool, str]:
    """
    Decide whether a service response is a failure.

    The simulated services (like many real APIs behind gateways) can return
    HTTP 200 with an error in the body, e.g. {"status_code": 504, ...} or
    {"status": "rejected"}. Checking only the HTTP status would report a
    still-failing call as a successful retry, so both are checked.
    """
    if http_status >= 400:
        return True, f"HTTP {http_status}"
    if not isinstance(body, dict):
        return False, ""
    code = body.get("status_code")
    if isinstance(code, int) and code >= 400:
        return True, f"HTTP {code} in response body ({body.get('detail', '')})"
    status = str(body.get("status", "")).lower()
    if status in ("error", "timeout", "rejected"):
        return True, f"status '{status}': {body.get('reason') or body.get('detail') or ''}".strip()
    return False, ""


async def call_with_backoff(
    url: str,
    order_data: dict,
    idem_key: str,
    order_id: str,
    max_attempts: int = MAX_ATTEMPTS,
    extra_headers: Optional[dict] = None,
) -> Tuple[bool, int, str]:
    """
    POST to `url` up to `max_attempts` times with 1s, 2s back-off between tries.
    Returns (succeeded, attempts_made, last_error).
    """
    last_error = ""
    for attempt in range(1, max_attempts + 1):
        if attempt > 1:
            await asyncio.sleep(2 ** (attempt - 2))   # 1s, 2s, ...
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    url,
                    json=order_data,
                    headers={
                        "Idempotency-Key": idem_key,
                        "X-Retry-Attempt": str(attempt),
                        "X-Original-Order": order_id,
                        **(extra_headers or {}),
                    },
                )
            try:
                body = resp.json()
            except ValueError:
                body = None
            failed, why = response_failed(resp.status_code, body)
            if not failed:
                return True, attempt, ""
            last_error = why
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
    return False, max_attempts, last_error


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    """
    Retry the failing service with exponential back-off.
    Attaches an Idempotency-Key header on every attempt so the
    downstream service can safely deduplicate retried requests.
    """
    service = failure.service
    url = URL_MAP.get(service)
    if not url:
        return Resolution(
            order_id=failure.order_id,
            action=ResolutionAction.ESCALATE,
            description=(
                f"Retry not possible — no retry endpoint for service '{service}'. "
                f"Escalating to operator."
            ),
            auto_applied=False,
            success=False,
            result="no_retry_endpoint — escalated"
        )

    idem_key = get_idempotency_key(failure.order_id, service)
    ok, attempts, last_error = await call_with_backoff(
        url, order_data, idem_key, failure.order_id)

    if ok:
        clear_idempotency_key(failure.order_id, service)
        return Resolution(
            order_id=failure.order_id,
            action=ResolutionAction.RETRY,
            description=(
                f"Retry attempt {attempts}/{MAX_ATTEMPTS} to {service} SUCCEEDED "
                f"(back-off 1s → 2s). Idempotency-Key: {idem_key}"
            ),
            auto_applied=True,
            success=True,
            result=f"success on attempt {attempts}"
        )

    return Resolution(
        order_id=failure.order_id,
        action=ResolutionAction.RETRY,
        description=(
            f"Retry exhausted after {MAX_ATTEMPTS} attempts to {service}. "
            f"Back-off: 1s → 2s. "
            f"Idempotency-Key {idem_key} preserved for audit. "
            f"Last error: {last_error or 'unknown'}. "
            f"Escalating to operator."
        ),
        auto_applied=True,
        success=False,
        result="exhausted — escalated"
    )
