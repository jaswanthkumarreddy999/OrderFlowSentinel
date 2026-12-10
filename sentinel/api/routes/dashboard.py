# sentinel/api/routes/dashboard.py — read-only views for the dashboard.

import time
from typing import Optional

from fastapi import APIRouter

from sentinel import llm, storage
from sentinel.analysis.clustering import cluster
from sentinel.detection.stage_watcher import watcher
from sentinel.feedback.feedback_store import feedback_store
from sentinel.impact import business_impact
from sentinel.pipeline import handling
from sentinel.resolution.policy_engine import policy_engine
from sentinel.state import state
from sentinel.telemetry.collector import collector

router = APIRouter(tags=["dashboard"])


@router.get("/health")
async def health():
    return {"service": "sentinel", "status": "ok", "llm": llm.status(), "storage": storage.stats()}


@router.get("/llm/status")
async def llm_status():
    """Which LLM provider diagnoses (or the rule engine), and call statistics."""
    return llm.status()


@router.get("/orders/{order_id}/timeline")
async def order_timeline(order_id: str):
    """Everything Sentinel knows about one order: its events, incidents (finished
    and still being handled) and early warnings."""
    events = collector.get_order_events(order_id)
    return {
        "order_id": order_id,
        "events": [e.model_dump(exclude_none=True, exclude={"downstream_result"}) for e in events],
        "incidents": state.incidents_for(order_id),
        "warnings": [w for w in watcher.warnings if w["order_id"] == order_id],
    }


@router.get("/dashboard/metrics")
async def get_metrics():
    m = state.metrics
    total_f = m["total_failures"] or 1
    awaiting = sum(1 for i in state.incidents
                   if not i["resolution"].get("success") and not i.get("operator"))
    return {
        **m,
        "uptime_seconds": round(time.time() - m["start_time"]),
        "auto_resolve_rate": round(m["auto_resolved"] / total_f * 100, 1),
        "escalation_rate":   round(m["escalated"] / total_f * 100, 1),
        "awaiting_operator": awaiting,
        "in_flight":         sum(len(v) for v in state.in_flight.values()) + handling(),
        "early_warnings":    len(watcher.warnings),
        "feedback_stats":    feedback_store.get_stats(),
        "llm":               llm.status(),
        "storage":           storage.stats(),
    }


@router.get("/dashboard/impact")
async def get_impact():
    """Business impact: orders and value recovered, SLA breaches avoided (see sentinel/impact.py)."""
    ids = collector.get_all_order_ids()
    return business_impact({oid: collector.get_order_events(oid) for oid in ids},
                           list(state.incidents),
                           {oid: state.order_data.get(oid, {}).get("order_value") for oid in ids})


@router.get("/dashboard/failures")
async def get_failures(limit: int = 20):
    return {"failures": list(reversed(state.failures))[:limit]}


@router.get("/dashboard/resolutions")
async def get_resolutions(limit: int = 20):
    return {"resolutions": list(reversed(state.resolutions))[:limit]}


@router.get("/dashboard/incidents")
async def get_incidents(limit: int = 500):
    """Failure + root cause + policy + resolution (+ operator decision) per incident, newest first."""
    return {"incidents": list(reversed(state.incidents))[:limit]}


@router.get("/dashboard/clusters")
async def get_clusters():
    """Correlated failures grouped into incidents (blast radius, active or not)."""
    return {"clusters": cluster(state.failures)}


@router.get("/dashboard/warnings")
async def get_warnings(limit: int = 50):
    """Predicted SLA breaches raised before the breach happened."""
    return {"warnings": list(reversed(watcher.warnings))[:limit]}


@router.get("/dashboard/baselines")
async def get_baselines():
    """Learned normal processing time per stage, and the early-warning threshold."""
    return {"baselines": [b.to_dict() for b in watcher.baselines.values()]}


@router.get("/dashboard/audit")
async def get_audit(limit: int = 200, order_id: Optional[str] = None):
    return {"audit": storage.get_audit(limit, order_id)}


@router.get("/dashboard/root_causes")
async def get_root_causes(limit: int = 20):
    return {"root_causes": list(reversed(state.root_causes))[:limit]}


@router.get("/dashboard/events")
async def get_events(limit: int = 30):
    return {"events": [e.model_dump() for e in collector.get_recent_events(limit)]}


@router.get("/dashboard/orders")
async def get_orders():
    order_ids = collector.get_active_orders(window_seconds=600)
    return {"orders": [collector.get_order_summary(oid) for oid in order_ids]}


@router.get("/dashboard/feedback")
async def get_feedback():
    return {
        "stats": feedback_store.get_stats(),
        "recent": feedback_store.get_recent(20),
        "total_resolved": feedback_store.total_resolved(),
        "total_escalated": feedback_store.total_escalated(),
        "learning": feedback_store.learning(),
    }


@router.get("/dashboard/policies")
async def get_policies():
    """All resolution policies — compliance transparency."""
    return {"policies": policy_engine.get_all_policies()}


@router.get("/dashboard/market")
async def get_market_data():
    """Market size context for the dashboard — from the Jatayu S6 use-case document."""
    return {
        "market_name": "Global Order Management Market",
        "unit": "Billion USD",
        "cagr_percent": 16.6,
        "projection_year": 2030,
        "projection_value": 199.1,
        "data_points": [
            {"year": 2024, "value": 72.4}, {"year": 2025, "value": 89.7},
            {"year": 2026, "value": 101.2}, {"year": 2027, "value": 119.8},
            {"year": 2028, "value": 142.1}, {"year": 2029, "value": 168.3},
            {"year": 2030, "value": 199.1},
        ],
        "source": "Jatayu Season 6 Use Case Document",
        "insight": (
            "The order management market is seeing strong growth driven by "
            "the rise in e-commerce and digital services. Projected to reach "
            "$199.1B by 2030 at ~16.6% CAGR — highlighting the urgent need "
            "for intelligent solutions like OrderFlow Sentinel."
        ),
    }
