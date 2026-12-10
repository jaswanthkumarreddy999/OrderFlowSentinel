# simulator/services/inventory_service.py
# Inventory Service — checks stock and calls payment.
# The same app runs twice: primary (8003) and fallback (8013). Each process
# has its own fault state, so Sentinel can re-route around a rate-limited
# primary to the healthy fallback.

import asyncio
import time
import httpx
from fastapi import FastAPI, Request
from pydantic import BaseModel
import os
from simulator.config import SERVICE_URLS, SLA_THRESHOLDS, idempotency_key
from simulator.services.common import (
    pooled,
    handoff_headers,
    emit_event, FaultState, TruthLog, make_router, stage_started, mark_recovery_requests
)

SERVICE = "inventory"
INSTANCE = os.environ.get("INVENTORY_INSTANCE", "primary")   # primary | fallback
# Each instance stands for a warehouse; the fallback doubles as the second
# warehouse Sentinel can source from when the first is out of stock.
WAREHOUSE = "Pune warehouse" if INSTANCE == "fallback" else "Mumbai warehouse"

app = FastAPI(title=f"Inventory Service ({INSTANCE})")
fault = FaultState()
truth = TruthLog(SERVICE)
app.include_router(make_router(SERVICE, fault, truth))
mark_recovery_requests(app)

# Simulated stock levels — auto-replenish so orders keep flowing
STOCK = {"PROD_001": 50, "PROD_002": 50, "PROD_003": 50}
REPLENISH_AT = 5   # restock when below this level
REPLENISH_TO = 50


RELEASED: set = set()   # orders whose reservation was released (released once only)


class OrderPayload(BaseModel):
    order_id: str
    customer_id: str
    product_id: str
    quantity: int
    address: str


class ReleasePayload(BaseModel):
    order_id: str
    product_id: str
    quantity: int = 1


@app.post("/release")
async def release(payload: ReleasePayload):
    """Put an order's reserved stock back. Idempotent per order."""
    if payload.order_id in RELEASED:
        return {"status": "ok", "replayed": True, "warehouse": WAREHOUSE}
    RELEASED.add(payload.order_id)
    STOCK[payload.product_id] = STOCK.get(payload.product_id, 0) + payload.quantity
    await emit_event({"order_id": payload.order_id, "service": SERVICE,
                      "event": "stock_released", "timestamp": time.time(),
                      "extra": {"warehouse": WAREHOUSE, "quantity": payload.quantity}})
    return {"status": "ok", "replayed": False, "warehouse": WAREHOUSE,
            "in_stock": STOCK[payload.product_id]}


async def _api_error(order_id: str, request: Request, code: int, error: str, detail: str):
    truth.record(order_id, "api_error", request, code=code, reason=error)
    await emit_event({
        "order_id": order_id, "service": SERVICE,
        "event": "api_error", "timestamp": time.time(),
        "status_code": code, "error": error,
        "extra": {"instance": INSTANCE},
    })
    return {"status_code": code, "detail": detail}


@app.post("/check")
async def check_inventory(order: OrderPayload, request: Request):
    start = time.time()
    await stage_started(SERVICE, order.order_id, request, start)

    if fault.fires("500"):
        return await _api_error(order.order_id, request, 500,
                                "Internal Server Error — inventory DB query failed",
                                "Internal Server Error")

    if fault.fires("503"):
        return await _api_error(order.order_id, request, 503,
                                "Service Unavailable — inventory DB overloaded",
                                "Service Unavailable")

    if fault.fires("429"):
        return await _api_error(order.order_id, request, 429,
                                "Too Many Requests — rate limit exceeded",
                                "Rate limit exceeded")

    if fault.fires("delay"):
        truth.record(order.order_id, "delay", request,
                     reason="injected processing delay",
                     onset=start + SLA_THRESHOLDS[SERVICE])
        await asyncio.sleep(SLA_THRESHOLDS[SERVICE] + 5)

    # Auto-replenish when low
    for prod in STOCK:
        if STOCK[prod] < REPLENISH_AT:
            STOCK[prod] = REPLENISH_TO

    # Stock-out fault: this warehouse has sold out of the item (a flash sale,
    # a late inbound shipment). Another warehouse may still have it.
    injected_stockout = fault.fires("stockout")
    available = 0 if injected_stockout else STOCK.get(order.product_id, 0)
    if available < order.quantity:
        reason = (f"Out of stock at the {WAREHOUSE}: {order.product_id} requested "
                  f"{order.quantity}, available {available}")
        truth.record(order.order_id, "rejection", request, reason=reason,
                     injected=injected_stockout)
        await emit_event({
            "order_id": order.order_id, "service": SERVICE,
            "event": "order_rejected", "timestamp": time.time(),
            "reason": reason, "fixable": True,
            "extra": {"instance": INSTANCE, "warehouse": WAREHOUSE},
        })
        return {"status": "rejected", "reason": reason, "warehouse": WAREHOUSE}

    # Reserve stock and call payment
    STOCK[order.product_id] = available - order.quantity
    downstream_start = time.time()
    try:
        async with pooled(timeout=SLA_THRESHOLDS["payment"] + 10) as client:
            resp = await client.post(
                f"{SERVICE_URLS['payment']}/charge",
                json=order.model_dump(),
                headers={"Idempotency-Key": idempotency_key(order.order_id, "payment"),
                         **handoff_headers(SERVICE, start)},
            )
            result = resp.json()
    except httpx.TimeoutException:
        result = {"status": "timeout", "service": "payment"}
    except Exception as e:
        result = {"status": "error", "detail": str(e)}
    downstream_time = time.time() - downstream_start

    await emit_event({
        "order_id": order.order_id, "service": SERVICE,
        "event": "stock_reserved", "timestamp": time.time(),
        "elapsed_seconds": round((time.time() - start) - downstream_time, 3),
        "downstream_result": result,
        "extra": {"instance": INSTANCE, "warehouse": WAREHOUSE},
    })
    return {"status": "ok", "stock_reserved": order.quantity,
            "instance": INSTANCE, "warehouse": WAREHOUSE, "downstream": result}


if __name__ == "__main__":
    import uvicorn
    from simulator.config import SERVICE_PORTS
    port_key = "inventory_fallback" if INSTANCE == "fallback" else "inventory"
    uvicorn.run("simulator.services.inventory_service:app",
                host="0.0.0.0", port=SERVICE_PORTS[port_key], reload=False)
