# sentinel/api/routes/telemetry.py — called by every order service.

from fastapi import APIRouter

from sentinel.pipeline import ingest
from sentinel.telemetry.models import OrderEvent

router = APIRouter(tags=["telemetry"])


@router.post("/telemetry/event")
async def ingest_event(event: OrderEvent):
    """Records the event, learns baselines, detects and handles failures."""
    await ingest(event)
    return {"status": "received"}
