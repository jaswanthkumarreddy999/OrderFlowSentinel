# sentinel/api/routes/telemetry.py — called by every order service.

from typing import List

from fastapi import APIRouter
from pydantic import BaseModel

from sentinel.pipeline import ingest
from sentinel.telemetry.models import OrderEvent

router = APIRouter(tags=["telemetry"])


@router.post("/telemetry/event")
async def ingest_event(event: OrderEvent):
    """Records the event, learns baselines, detects and handles failures."""
    await ingest(event)
    return {"status": "received"}


class EventBatch(BaseModel):
    events: List[OrderEvent]


@router.post("/telemetry/events")
async def ingest_events(batch: EventBatch):
    """Several events in one call, oldest first: how services ship telemetry under
    load. Each is recorded and checked in order; failures are handled in the background."""
    for event in batch.events:
        await ingest(event)
    return {"status": "received", "events": len(batch.events)}
