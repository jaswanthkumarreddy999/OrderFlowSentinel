# simulator/services/oms_service.py
# Order Management System — accepts orders and forwards to inventory

import asyncio, time, httpx
from fastapi import FastAPI, Request
from pydantic import BaseModel
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from simulator.config import SERVICE_URLS, SLA_THRESHOLDS
from simulator.services.common import (
    emit_event, FaultState, TruthLog, make_router, stage_started, mark_recovery_requests, has_valid_token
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
        async with httpx.AsyncClient(timeout=SLA_THRESHOLDS["inventory"] + 10) as client:
            resp = await client.post(
                f"{SERVICE_URLS['inventory']}/check",
                json=order.model_dump()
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
