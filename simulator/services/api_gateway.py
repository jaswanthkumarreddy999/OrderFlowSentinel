# simulator/services/api_gateway.py
# API Gateway — single entry point for all orders, routes to OMS

import time
import uuid
import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
from simulator.config import PRODUCT_PRICES, SERVICE_URLS
from simulator.services.common import emit_event

# End-to-end budget for the whole pipeline. Generous on purpose: per-stage SLA
# breaches are detected by the stages themselves, so the gateway should not
# raise a duplicate "OMS timeout" for a delay that happened further downstream.
PIPELINE_TIMEOUT = 60

app = FastAPI(title="API Gateway")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class OrderRequest(BaseModel):
    customer_id: str
    product_id: str
    quantity: int
    address: str
    order_id: Optional[str] = None


@app.get("/health")
async def health():
    return {"service": "api_gateway", "status": "ok"}


@app.post("/order")
async def place_order(req: OrderRequest):
    order_id = req.order_id or f"ORD-{uuid.uuid4().hex[:8].upper()}"
    start = time.time()

    await emit_event({
        "order_id": order_id,
        "service": "api_gateway",
        "event": "order_initiated",
        "timestamp": start,
        "customer_id": req.customer_id,
        "product_id": req.product_id,
        "quantity": req.quantity,
        "address": req.address,
        "amount": round(PRODUCT_PRICES.get(req.product_id, 100.0) * req.quantity, 2),
    })

    payload = {
        "order_id": order_id,
        "customer_id": req.customer_id,
        "product_id": req.product_id,
        "quantity": req.quantity,
        "address": req.address
    }

    try:
        async with httpx.AsyncClient(timeout=PIPELINE_TIMEOUT) as client:
            resp = await client.post(f"{SERVICE_URLS['oms']}/order", json=payload)
            result = resp.json()
    except httpx.TimeoutException:
        result = {"status": "timeout", "service": "oms"}
        await emit_event({
            "order_id": order_id, "service": "api_gateway",
            "event": "api_error", "timestamp": time.time(),
            "status_code": 504, "error": "OMS timeout"
        })
    except Exception as e:
        result = {"status": "error", "detail": str(e)}

    await emit_event({
        "order_id": order_id, "service": "api_gateway",
        "event": "order_completed",
        "timestamp": time.time(),
        "total_elapsed": round(time.time() - start, 3),
        "result": result
    })

    return {"order_id": order_id, "result": result}


if __name__ == "__main__":
    import uvicorn
    from simulator.config import SERVICE_PORTS
    uvicorn.run("simulator.services.api_gateway:app",
                host="0.0.0.0", port=SERVICE_PORTS["api_gateway"], reload=False)
