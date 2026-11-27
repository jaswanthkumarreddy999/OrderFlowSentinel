# sentinel/api.py
# Main Sentinel API — receives telemetry, runs the pipeline, serves the dashboard

import time
from typing import List
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sentinel.telemetry.models import (
    OrderEvent, DetectedFailure, RootCause, Resolution, FailureType
)
from sentinel.telemetry.collector import collector
from sentinel.detection.failure_detector import detector
from sentinel.analysis import llm_root_cause
from sentinel import llm
from sentinel.resolution.resolution_engine import resolution_engine
from sentinel.feedback.feedback_store import feedback_store

app = FastAPI(title="OrderFlow Sentinel", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── In-memory state for dashboard ──────────────────────────────────────────────
_failures:   List[dict] = []
_root_causes: List[dict] = []
_resolutions: List[dict] = []

# Track order data for re-submission actions
_order_data_cache: dict = {}

_metrics = {
    "total_orders":    0,
    "total_failures":  0,
    "auto_resolved":   0,
    "escalated":       0,
    "start_time":      time.time(),
}


# ── Resolution guard — prevents infinite retry loops ─────────────────────────
# Recovery actions re-call services, which emit fresh telemetry. If the fault
# is still there, that telemetry reports the SAME failure again; acting on it
# would start a retry loop. So each distinct failure is handled once:
#   key = (order_id, service, failure_type)
# A *different* failure later in the same order (e.g. payment recovers, then
# provisioning rejects the address) is still handled.
# SLA delays cascade upstream, so only the first delay per order is handled.
_handled: dict = {}          # insertion-ordered set of handled keys
_HANDLED_LIMIT = 5000

# Full record per incident (failure + root cause + resolution) — used by the
# dashboard and the evaluation harness
_incidents: List[dict] = []


def _guard_key(failure: DetectedFailure) -> tuple:
    if failure.failure_type == FailureType.DELAY:
        return (failure.order_id, "*", FailureType.DELAY.value)
    return (failure.order_id, failure.service, failure.failure_type.value)


def _mark_handled(key: tuple):
    _handled[key] = True
    if len(_handled) > _HANDLED_LIMIT:
        _handled.pop(next(iter(_handled)))


def _push(lst: list, item, limit: int = 500):
    lst.append(item)
    if len(lst) > limit:
        lst.pop(0)


# ── Telemetry Ingestion ────────────────────────────────────────────────────────

@app.post("/telemetry/event")
async def ingest_event(event: OrderEvent):
    """
    Called by every simulated service when something happens.
    Runs the full detection → analysis → resolution pipeline.
    """
    collector.record(event)

    # Cache order data for resolution resubmission
    if event.order_id not in _order_data_cache:
        _order_data_cache[event.order_id] = {}
    if event.customer_id: _order_data_cache[event.order_id]["customer_id"] = event.customer_id
    if event.product_id:  _order_data_cache[event.order_id]["product_id"]  = event.product_id
    if event.quantity:    _order_data_cache[event.order_id]["quantity"]     = event.quantity
    if event.address:     _order_data_cache[event.order_id]["address"]      = event.address
    _order_data_cache[event.order_id]["order_id"] = event.order_id

    # Count unique orders
    if event.event == "order_initiated":
        _metrics["total_orders"] += 1

    # Run detection
    order_events = collector.get_order_events(event.order_id)
    failure = detector.inspect(event, order_events)
    if not failure:
        return {"status": "received"}

    key = _guard_key(failure)
    if key in _handled:
        return {"status": "received", "note": "failure already being handled"}
    # Mark BEFORE the async action runs, so telemetry produced by the
    # recovery itself can't trigger a second, concurrent resolution
    _mark_handled(key)

    _metrics["total_failures"] += 1
    failure_record = failure.model_dump()
    failure_record["recovered"] = None      # unknown until the resolution finishes
    _push(_failures, failure_record)

    # Root-cause analysis — Claude reads the order's event timeline;
    # falls back to the rule knowledge base if Claude is unavailable
    rc = await llm_root_cause.analyse(failure, order_events)
    _push(_root_causes, rc.model_dump())

    # Resolution
    order_data = _order_data_cache.get(event.order_id, {"order_id": event.order_id})
    resolution = await resolution_engine.resolve(failure, rc, order_data)
    _push(_resolutions, resolution.model_dump())
    failure_record["recovered"] = resolution.success   # lets the UI show recovered hops
    _push(_incidents, {
        "failure":    failure.model_dump(),
        "root_cause": rc.model_dump(),
        "resolution": resolution.model_dump(),
    }, limit=5000)

    # Feedback
    feedback_store.record(
        order_id=failure.order_id,
        action=resolution.action.value,
        result=resolution.result or "",
        failure_type=failure.failure_type.value,
        success=resolution.success,
    )

    if resolution.success:
        _metrics["auto_resolved"] += 1
    else:
        _metrics["escalated"] += 1

    # Log to console
    icon = "🔧" if resolution.success else "🚨"
    print(f"  {icon} [{failure.failure_type.value.upper()}] "
          f"Order {event.order_id} @ {failure.service} → {resolution.action.value} "
          f"({resolution.result})")

    return {"status": "received"}


# ── Dashboard API ──────────────────────────────────────────────────────────────

@app.get("/dashboard/metrics")
async def get_metrics():
    uptime = round(time.time() - _metrics["start_time"])
    total_f = _metrics["total_failures"] or 1
    return {
        **_metrics,
        "uptime_seconds": uptime,
        "auto_resolve_rate": round(_metrics["auto_resolved"] / total_f * 100, 1),
        "escalation_rate":   round(_metrics["escalated"]    / total_f * 100, 1),
        "feedback_stats":    feedback_store.get_stats(),
        "llm":               llm.status(),
    }


@app.get("/dashboard/failures")
async def get_failures(limit: int = 20):
    return {"failures": list(reversed(_failures))[:limit]}


@app.get("/dashboard/resolutions")
async def get_resolutions(limit: int = 20):
    return {"resolutions": list(reversed(_resolutions))[:limit]}


@app.get("/dashboard/incidents")
async def get_incidents(limit: int = 500):
    """Failure + root cause + resolution for each incident, newest first."""
    return {"incidents": list(reversed(_incidents))[:limit]}


@app.get("/dashboard/root_causes")
async def get_root_causes(limit: int = 20):
    return {"root_causes": list(reversed(_root_causes))[:limit]}


@app.get("/dashboard/events")
async def get_events(limit: int = 30):
    events = collector.get_recent_events(limit)
    return {"events": [e.model_dump() for e in events]}


@app.get("/dashboard/orders")
async def get_orders():
    order_ids = collector.get_active_orders(window_seconds=600)
    summaries = [collector.get_order_summary(oid) for oid in order_ids]
    return {"orders": summaries}


@app.get("/dashboard/feedback")
async def get_feedback():
    return {
        "stats": feedback_store.get_stats(),
        "recent": feedback_store.get_recent(20),
        "total_resolved": feedback_store.total_resolved(),
        "total_escalated": feedback_store.total_escalated(),
    }


@app.get("/dashboard/policies")
async def get_policies():
    """Return all defined resolution policies — compliance transparency."""
    from sentinel.resolution.policy_engine import policy_engine
    return {"policies": policy_engine.get_all_policies()}


@app.get("/dashboard/market")
async def get_market_data():
    """Market size context for the dashboard — from Jatayu S6 PPT data."""
    return {
        "market_name": "Global Order Management Market",
        "unit": "Billion USD",
        "cagr_percent": 16.6,
        "projection_year": 2030,
        "projection_value": 199.1,
        "data_points": [
            {"year": 2024, "value": 72.4},
            {"year": 2025, "value": 89.7},
            {"year": 2026, "value": 101.2},
            {"year": 2027, "value": 119.8},
            {"year": 2028, "value": 142.1},
            {"year": 2029, "value": 168.3},
            {"year": 2030, "value": 199.1},
        ],
        "source": "Jatayu Season 6 Use Case Document",
        "insight": (
            "The order management market is seeing strong growth driven by "
            "the rise in e-commerce and digital services. Projected to reach "
            "$199.1B by 2030 at ~16.6% CAGR — highlighting the urgent need "
            "for intelligent solutions like OrderFlow Sentinel."
        )
    }


@app.get("/health")
async def health():
    return {"service": "sentinel", "status": "ok", "llm": llm.status()}


@app.get("/llm/status")
async def llm_status():
    """Whether diagnosis uses Claude or the rule engine, and call statistics."""
    return llm.status()


@app.post("/reset")
async def reset_all():
    """Clear all in-memory data — failures, resolutions, events, metrics."""
    _failures.clear()
    _root_causes.clear()
    _resolutions.clear()
    _incidents.clear()
    _order_data_cache.clear()
    _handled.clear()
    collector._events.clear()
    collector._all_events.clear()
    feedback_store._records.clear()
    feedback_store._stats.clear()
    _metrics["total_orders"]   = 0
    _metrics["total_failures"] = 0
    _metrics["auto_resolved"]  = 0
    _metrics["escalated"]      = 0
    _metrics["start_time"]     = time.time()
    return {"status": "reset", "message": "All data cleared"}




# ── Proxy endpoints for Fault Injector (avoids browser CORS on port 8010) ──

import httpx as _httpx

from simulator.config import INJECTOR_URL, SERVICE_URLS


@app.post("/proxy/order")
async def proxy_order(payload: dict):
    """Forward an order to the API Gateway — lets the dashboard call only port 9000."""
    try:
        async with _httpx.AsyncClient(timeout=60.0) as client:
            r = await client.post(f"{SERVICE_URLS['api_gateway']}/order", json=payload)
            return r.json()
    except _httpx.ConnectError:
        return {"error": "API Gateway unreachable (port 8001)"}
    except Exception as e:
        return {"error": str(e)}


@app.post("/proxy/inject/{scenario}")
async def proxy_inject(scenario: str):
    try:
        async with _httpx.AsyncClient(timeout=5.0) as client:
            r = await client.post(f"{INJECTOR_URL}/inject/{scenario}")
            return r.json()
    except Exception as e:
        return {"error": str(e)}


@app.post("/proxy/clear_all")
async def proxy_clear_all():
    try:
        async with _httpx.AsyncClient(timeout=5.0) as client:
            r = await client.post(f"{INJECTOR_URL}/clear_all")
            return r.json()
    except Exception as e:
        return {"error": str(e)}


@app.post("/delete-order")
async def delete_order(payload: dict):
    """Remove a single order and all its associated data from memory."""
    order_id = payload.get("order_id")
    if not order_id:
        return {"error": "order_id required"}

    # Remove from telemetry collector
    if order_id in collector._events:
        del collector._events[order_id]
    collector._all_events = [e for e in collector._all_events if e.order_id != order_id]

    # Remove from in-memory lists
    global _failures, _root_causes, _resolutions, _incidents
    removed_f = [f for f in _failures    if f.get("order_id") == order_id]
    _failures    = [f for f in _failures    if f.get("order_id") != order_id]
    _root_causes = [r for r in _root_causes if r.get("order_id") != order_id]
    _resolutions = [r for r in _resolutions if r.get("order_id") != order_id]
    _incidents   = [i for i in _incidents if i["failure"].get("order_id") != order_id]

    # Adjust metrics
    if removed_f:
        _metrics["total_failures"] = max(0, _metrics["total_failures"] - len(removed_f))
    if order_id in _order_data_cache:
        del _order_data_cache[order_id]

    return {"deleted": order_id, "failures_removed": len(removed_f)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("sentinel.api:app", host="0.0.0.0", port=9000, reload=False)
