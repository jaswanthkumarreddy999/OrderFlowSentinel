# simulator/services/notification_service.py
# Notification Service — final step, sends order confirmation

import time
from fastapi import FastAPI, Request
from pydantic import BaseModel
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from simulator.services.common import emit_event, FaultState, TruthLog, make_router, stage_started, mark_recovery_requests

SERVICE = "notification"
app = FastAPI(title="Notification Service")
fault = FaultState()      # types: None | "500"
truth = TruthLog(SERVICE)
app.include_router(make_router(SERVICE, fault, truth))
mark_recovery_requests(app)


class NotificationPayload(BaseModel):
    order_id: str
    customer_id: str
    product_id: str
    quantity: int
    address: str
    message: str = "Your order has been activated!"


@app.post("/send")
async def send_notification(payload: NotificationPayload, request: Request):
    await stage_started(SERVICE, payload.order_id, request)
    if fault.fires("500"):
        truth.record(payload.order_id, "api_error", request, code=500,
                     reason="notification service crash")
        await emit_event({
            "order_id": payload.order_id, "service": SERVICE,
            "event": "api_error", "timestamp": time.time(),
            "status_code": 500, "error": "Notification service crash"
        })
        return {"status_code": 500, "detail": "Notification service error"}

    # Simulate sending email/SMS (just log it)
    await emit_event({
        "order_id": payload.order_id, "service": SERVICE,
        "event": "notification_sent", "timestamp": time.time(),
        "customer_id": payload.customer_id,
        "message": payload.message
    })
    print(f"  [NOTIFICATION] Order {payload.order_id} → {payload.customer_id}: {payload.message}")
    return {"status": "ok", "sent_to": payload.customer_id}


if __name__ == "__main__":
    import uvicorn
    from simulator.config import SERVICE_PORTS
    uvicorn.run("simulator.services.notification_service:app",
                host="0.0.0.0", port=SERVICE_PORTS["notification"], reload=False)
