# simulator/services/payment_service.py
# Payment Service — charges customer and calls provisioning

import asyncio
import time
import httpx
from fastapi import FastAPI, Request
from pydantic import BaseModel
from simulator.config import PRODUCT_PRICES, SERVICE_URLS, SLA_THRESHOLDS
from simulator.services.common import (
    pooled,
    handoff_headers,
    emit_event, FaultState, TruthLog, make_router, stage_started, mark_recovery_requests, has_valid_token
)

SERVICE = "payment"
app = FastAPI(title="Payment Service")
# types: None | "504" | "500" | "401" | "422" | "delay" | "credit" | "lost_response"
fault = FaultState()
truth = TruthLog(SERVICE)


# ── Charge ledger + idempotency ─────────────────────────────────────────────
# Every real charge is recorded here, so duplicate charges can be counted.
# A charge made with an Idempotency-Key is remembered by that key: a repeat
# request with the same key does NOT charge again, it replays the result.
LEDGER: list = []           # one entry per real money movement
_CHARGED_BY_KEY: dict = {}  # Idempotency-Key -> ledger entry
REFUNDS: dict = {}          # order_id -> refund entry (an order is refunded at most once)


def _clear_ledger():
    LEDGER.clear()
    _CHARGED_BY_KEY.clear()
    REFUNDS.clear()


app.include_router(make_router(SERVICE, fault, truth, on_clear=_clear_ledger))
mark_recovery_requests(app)


@app.get("/ledger")
async def ledger():
    """Real charges made, and orders charged more than once (should be none)."""
    counts: dict = {}
    for c in LEDGER:
        counts[c["order_id"]] = counts.get(c["order_id"], 0) + 1
    return {
        "charges": LEDGER,
        "charges_per_order": counts,
        "duplicate_charged_orders": sorted(o for o, n in counts.items() if n > 1),
        "refunds": list(REFUNDS.values()),
    }


class RefundPayload(BaseModel):
    order_id: str
    reason: str = ""


@app.post("/refund")
async def refund(payload: RefundPayload):
    """Refund an order's charge. Idempotent: a repeat returns the first refund."""
    if payload.order_id in REFUNDS:
        return {"status": "ok", "replayed": True, **REFUNDS[payload.order_id]}
    charged = sum(c["amount"] for c in LEDGER if c["order_id"] == payload.order_id)
    if charged <= 0:
        return {"status": "rejected", "reason": "Nothing was charged for this order"}
    entry = {"order_id": payload.order_id, "amount": charged, "reason": payload.reason,
             "timestamp": time.time()}
    REFUNDS[payload.order_id] = entry
    await emit_event({"order_id": payload.order_id, "service": SERVICE,
                      "event": "payment_refunded", "timestamp": time.time(),
                      "amount": charged, "reason": payload.reason})
    return {"status": "ok", "replayed": False, **entry}

# High credit limits so orders only fail when a fault is deliberately injected.
# CUST_001-003 are the demo's customers; the rest are the Stress Test's, which
# gives every order its own customer so no two orders look like duplicates.
CREDIT_LIMITS = {f"CUST_{i:03d}": 99999.0 for i in range(1, 10000)}
# Limit applied when the "credit" fault is injected (a customer on a low limit)
LOW_CREDIT_LIMIT = 100.0


class OrderPayload(BaseModel):
    order_id: str
    customer_id: str
    product_id: str
    quantity: int
    address: str


async def _api_error(order_id: str, request: Request, code: int, error: str, detail: str):
    truth.record(order_id, "api_error", request, code=code, reason=error)
    await emit_event({
        "order_id": order_id, "service": SERVICE,
        "event": "api_error", "timestamp": time.time(),
        "status_code": code, "error": error
    })
    return {"status_code": code, "detail": detail}


@app.post("/charge")
async def charge(order: OrderPayload, request: Request):
    start = time.time()
    await stage_started(SERVICE, order.order_id, request, start)

    # Expired-token fault: only calls carrying a freshly issued token get through
    if fault.type == "401" and not has_valid_token(request) and fault.fires("401"):
        return await _api_error(order.order_id, request, 401,
                                "Unauthorized — service access token expired",
                                "Unauthorized")

    # Unplanned fault: the payment provider changed its API overnight. Nothing in
    # Sentinel was written for HTTP 422 — it shows how an unknown error is handled.
    if fault.fires("422"):
        return await _api_error(order.order_id, request, 422,
                                "Unprocessable Entity — provider now requires field "
                                "'mandate_ref' (API version 2026-12 not supported)",
                                "Unprocessable Entity")

    if fault.fires("504"):
        return await _api_error(order.order_id, request, 504,
                                "Gateway Timeout — payment provider unreachable",
                                "Gateway Timeout")

    if fault.fires("500"):
        return await _api_error(order.order_id, request, 500,
                                "Internal Server Error — payment processor crash",
                                "Internal Server Error")

    if fault.fires("delay"):
        truth.record(order.order_id, "delay", request,
                     reason="injected processing delay",
                     onset=start + SLA_THRESHOLDS[SERVICE])
        await asyncio.sleep(SLA_THRESHOLDS[SERVICE] + 5)

    # Check credit limit
    price = PRODUCT_PRICES.get(order.product_id, 100.0) * order.quantity
    limit = CREDIT_LIMITS.get(order.customer_id, 500.0)
    injected_credit = fault.fires("credit")
    if injected_credit:
        limit = LOW_CREDIT_LIMIT

    # A credit override (approved by Sentinel within policy, or by Finance)
    # lets this order through up to the approved amount
    try:
        override = float(request.headers.get("X-Credit-Override") or 0)
    except ValueError:
        override = 0.0
    if override >= price:
        limit = max(limit, override)

    if price > limit:
        reason = f"Credit limit exceeded: order total ${price:.2f}, limit ${limit:.2f}"
        truth.record(order.order_id, "rejection", request, reason=reason,
                     injected=injected_credit)
        await emit_event({
            "order_id": order.order_id, "service": SERVICE,
            "event": "order_rejected", "timestamp": time.time(),
            "reason": reason
        })
        return {"status": "rejected", "reason": reason}

    # Charge — exactly once per Idempotency-Key
    idem_key = request.headers.get("Idempotency-Key")
    previous = _CHARGED_BY_KEY.get(idem_key) if idem_key else None
    replayed = previous is not None
    if not replayed:
        entry = {"order_id": order.order_id, "amount": price,
                 "idempotency_key": idem_key, "timestamp": time.time()}
        LEDGER.append(entry)
        if idem_key:
            _CHARGED_BY_KEY[idem_key] = entry

        # Lost-response fault: the charge went through, but the reply never
        # reaches the caller (gateway timeout after the processor accepted).
        # The caller cannot tell it from a failed charge, so it retries —
        # only the Idempotency-Key stops that retry charging a second time.
        if fault.fires("lost_response"):
            return await _api_error(order.order_id, request, 504,
                                    "Gateway Timeout — payment response lost after charge",
                                    "Gateway Timeout")

    # Charged (now or earlier) — call provisioning
    downstream_start = time.time()
    try:
        async with pooled(timeout=SLA_THRESHOLDS["provisioning"] + 10) as client:
            resp = await client.post(
                f"{SERVICE_URLS['provisioning']}/activate",
                json=order.model_dump(),
                headers=handoff_headers(SERVICE, start),
            )
            result = resp.json()
    except httpx.TimeoutException:
        result = {"status": "timeout", "service": "provisioning"}
    except Exception as e:
        result = {"status": "error", "detail": str(e)}
    downstream_time = time.time() - downstream_start

    await emit_event({
        "order_id": order.order_id, "service": SERVICE,
        "event": "payment_charged", "timestamp": time.time(),
        "amount": price,
        "elapsed_seconds": round((time.time() - start) - downstream_time, 3),
        "downstream_result": result
    })
    return {"status": "ok", "amount_charged": price, "idempotent_replay": replayed,
            "downstream": result}


if __name__ == "__main__":
    import uvicorn
    from simulator.config import SERVICE_PORTS
    uvicorn.run("simulator.services.payment_service:app",
                host="0.0.0.0", port=SERVICE_PORTS["payment"], reload=False)
