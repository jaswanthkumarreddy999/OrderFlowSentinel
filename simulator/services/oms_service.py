# simulator/services/oms_service.py
# Order Management System — accepts orders and forwards to inventory

import asyncio
import time
import httpx
from fastapi import FastAPI, Request
from pydantic import BaseModel
from simulator.config import SERVICE_URLS, SLA_THRESHOLDS
from simulator.services.common import (
    pooled,
    handoff_headers,
    emit_event, FaultState, TruthLog, make_router, stage_started, mark_recovery_requests
)

SERVICE = "oms"
app = FastAPI(title="OMS Service")

# Fault state — controlled by fault injector. Types: None | "500" | "delay" | "reject"
fault = FaultState()
truth = TruthLog(SERVICE)
app.include_router(make_router(SERVICE, fault, truth))
mark_recovery_requests(app)


class Order(BaseModel):
    order_id: str
    customer_id: str
    product_id: str
    quantity: int
    address: str


CANCELLED: dict = {}   # order_id -> cancellation record


class CancelPayload(BaseModel):
    order_id: str
    reason: str = ""


@app.post("/cancel")
async def cancel_order(payload: CancelPayload):
    """Cancel an order. Idempotent: cancelling twice returns the first cancellation."""
    if payload.order_id in CANCELLED:
        return {"status": "ok", "replayed": True, **CANCELLED[payload.order_id]}
    rec = {"order_id": payload.order_id, "reason": payload.reason, "timestamp": time.time()}
    CANCELLED[payload.order_id] = rec
    await emit_event({"order_id": payload.order_id, "service": SERVICE,
                      "event": "order_cancelled", "timestamp": time.time(),
                      "reason": payload.reason})
    return {"status": "ok", "replayed": False, **rec}


@app.post("/order")
async def receive_order(order: Order, request: Request):
    start = time.time()
    await stage_started(SERVICE, order.order_id, request, start)
    await emit_event({
        "order_id": order.order_id,
        "service": SERVICE,
        "event": "order_received",
        "timestamp": start,
        "status": "processing"
    })

    # --- Simulate fault ---
    if fault.fires("500"):
        truth.record(order.order_id, "api_error", request, code=500,
                     reason="DB connection lost")
        await emit_event({
            "order_id": order.order_id, "service": SERVICE,
            "event": "api_error", "timestamp": time.time(),
            "status_code": 500, "error": "Internal Server Error — DB connection lost"
        })
        return {"status_code": 500, "detail": "Internal Server Error"}

    if fault.fires("delay"):
        truth.record(order.order_id, "delay", request,
                     reason="injected processing delay",
                     onset=start + SLA_THRESHOLDS[SERVICE])
        await asyncio.sleep(SLA_THRESHOLDS[SERVICE] + 4)  # Exceed SLA

    if fault.fires("reject"):
        truth.record(order.order_id, "rejection", request,
                     reason="Duplicate order detected")
        await emit_event({
            "order_id": order.order_id, "service": SERVICE,
            "event": "order_rejected", "timestamp": time.time(),
            "reason": "Duplicate order detected"
        })
        return {"status": "rejected", "reason": "Duplicate order detected"}

    # --- Normal flow — call inventory ---
    downstream_start = time.time()
    try:
        async with pooled(timeout=SLA_THRESHOLDS["inventory"] + 10) as client:
            resp = await client.post(
                f"{SERVICE_URLS['inventory']}/check",
                json=order.model_dump(),
                headers=handoff_headers(SERVICE, start),
            )
            result = resp.json()
    except httpx.TimeoutException:
        result = {"status": "timeout", "service": "inventory"}
    except Exception as e:
        result = {"status": "error", "detail": str(e)}
    downstream_time = time.time() - downstream_start

    # Report OWN processing time only — downstream slowness is attributed
    # to the downstream service, not to OMS
    own_elapsed = (time.time() - start) - downstream_time
    await emit_event({
        "order_id": order.order_id, "service": SERVICE,
        "event": "order_forwarded", "timestamp": time.time(),
        "elapsed_seconds": round(own_elapsed, 3),
        "downstream_result": result
    })
    return {"status": "ok", "order_id": order.order_id, "downstream": result}


if __name__ == "__main__":
    import uvicorn
    from simulator.config import SERVICE_PORTS
    uvicorn.run("simulator.services.oms_service:app",
                host="0.0.0.0", port=SERVICE_PORTS["oms"], reload=False)
