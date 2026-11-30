# sentinel/api.py
# Main Sentinel API — receives telemetry, runs the pipeline, serves the dashboard
#
#   telemetry ─▶ detect ─▶ diagnose (LLM / rules) ─▶ policy ─▶ recover ─▶ feedback
#                  ▲                                            │
#   stage watcher ─┘ (stuck stages, predicted SLA breaches)     └▶ SQLite + audit trail
#
# Operator endpoints (approve / resolve / reject, reset, delete) require the
# header  X-Operator-Key: <SENTINEL_OPERATOR_KEY>  (default for local demos:
# "operator-demo" — set your own in production).

import asyncio, os, time
from contextlib import asynccontextmanager
from typing import List, Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from sentinel.telemetry.models import (
    OrderEvent, DetectedFailure, FailureType, ResolutionAction
)
from sentinel.telemetry.collector import collector
from sentinel.detection.failure_detector import detector
from sentinel.detection.stage_watcher import watcher
from sentinel.analysis import llm_root_cause
from sentinel.analysis.clustering import cluster
from sentinel import llm, storage
from sentinel.resolution.resolution_engine import resolution_engine
from sentinel.resolution.policy_engine import policy_engine
from sentinel.resolution.actions import (
    retry_action, reroute_action, enrich_action, token_refresh_action,
    alternate_source_action, reschedule_action,
)
from sentinel.feedback.feedback_store import feedback_store

OPERATOR_KEY = os.environ.get("SENTINEL_OPERATOR_KEY", "operator-demo")
WATCH_INTERVAL_S = 0.25

# ── In-memory views (rebuilt from SQLite on start-up) ─────────────────────────
_failures:    List[dict] = []
_root_causes: List[dict] = []
_resolutions: List[dict] = []
_incidents:   List[dict] = []     # failure + root cause + resolution (+ operator) per incident
_order_data_cache: dict = {}
_in_flight: dict = {}             # order_id → incidents still being diagnosed / resolved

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
# SLA delays cascade upstream, so only the first delay per order is handled.
_handled: dict = {}
_HANDLED_LIMIT = 5000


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


def _require_operator(key: Optional[str]):
    if key != OPERATOR_KEY:
        raise HTTPException(status_code=401, detail="Operator key required (X-Operator-Key header)")


# ── The pipeline for one failure ──────────────────────────────────────────────

async def handle_failure(failure: DetectedFailure, order_events: List[OrderEvent],
                         detected_by: str = "detector"):
    key = _guard_key(failure)
    if key in _handled:
        return None
    # Mark BEFORE any await, so telemetry produced by the recovery itself
    # can't trigger a second, concurrent resolution
    _mark_handled(key)

    _metrics["total_failures"] += 1
    failure_record = failure.model_dump()
    failure_record["recovered"] = None          # unknown until the resolution finishes
    _push(_failures, failure_record)
    # Visible while it is being handled, so a live walkthrough can show each step
    incident = {"failure": failure_record, "root_cause": None, "policy": None,
                "resolution": None, "detected_by": detected_by, "operator": None}
    _in_flight.setdefault(failure.order_id, []).append(incident)
    storage.audit(detected_by, "failure_detected", failure.order_id,
                  service=failure.service, failure_type=failure.failure_type.value,
                  error_code=failure.error_code, message=failure.error_msg)

    # Diagnose — an LLM reads the order's event timeline; rules if unavailable
    rc = await llm_root_cause.analyse(failure, order_events)
    _push(_root_causes, rc.model_dump())
    incident["root_cause"] = rc.model_dump()
    storage.audit(rc.source, "diagnosed", failure.order_id,
                  failing_hop=rc.failing_hop, cause=rc.cause, confidence=rc.confidence,
                  suggested_action=rc.suggested_action.value,
                  rule_action=rc.rule_action.value if rc.rule_action else None,
                  fallback_reason=rc.fallback_reason)

    # Policy decision (recorded for the audit trail), then recover
    policy = policy_engine.check(failure.failure_type, failure.service, rc.suggested_action)
    storage.audit("policy_engine", "policy_checked", failure.order_id,
                  action=rc.suggested_action.value, auto_allowed=policy["auto_allowed"],
                  policy_id=policy["policy_id"], reason=policy["policy_reason"])
    incident["policy"] = {"action": rc.suggested_action.value, "auto_allowed": policy["auto_allowed"],
                          "reason": policy["policy_reason"], "policy_id": policy["policy_id"]}

    order_data = _order_data_cache.get(failure.order_id, {"order_id": failure.order_id})
    resolution = await resolution_engine.resolve(failure, rc, order_data)
    _push(_resolutions, resolution.model_dump())
    failure_record["recovered"] = resolution.success
    storage.audit("sentinel", "auto_recovered" if resolution.success else
                  ("recovery_failed" if resolution.auto_applied else "escalated_to_operator"),
                  failure.order_id, action=resolution.action.value, result=resolution.result)

    incident["resolution"] = resolution.model_dump()
    incident["id"] = storage.save_incident(incident)
    _push(_incidents, incident, limit=5000)
    pending = _in_flight.get(failure.order_id, [])
    if incident in pending:
        pending.remove(incident)
    if not pending:
        _in_flight.pop(failure.order_id, None)

    feedback_store.record(order_id=failure.order_id, action=resolution.action.value,
                          result=resolution.result or "", failure_type=failure.failure_type.value,
                          success=resolution.success)
    _metrics["auto_resolved" if resolution.success else "escalated"] += 1

    icon = "🔧" if resolution.success else "🚨"
    print(f"  {icon} [{failure.failure_type.value.upper()}] Order {failure.order_id} @ "
          f"{failure.service} → {resolution.action.value} ({resolution.result}) "
          f"[diagnosed by {rc.source}, detected by {detected_by}]")
    return incident


# ── Background stage watcher ──────────────────────────────────────────────────

async def _watch_loop():
    while True:
        try:
            await asyncio.sleep(WATCH_INTERVAL_S)
            orders = {oid: collector.get_order_events(oid)
                      for oid in collector.get_active_orders(window_seconds=120)}
            before = len(watcher.warnings)
            for breach in watcher.scan(orders):
                asyncio.create_task(handle_failure(
                    breach, collector.get_order_events(breach.order_id), detected_by="stage_watcher"))
            for w in watcher.warnings[before:]:
                storage.audit("stage_watcher", "sla_breach_predicted", w["order_id"],
                              service=w["service"], elapsed_s=w["elapsed_s"],
                              lead_time_s=w["lead_time_s"], message=w["message"])
        except asyncio.CancelledError:
            raise
        except Exception as e:                    # never let the watcher die
            print(f"  [watcher] error: {e}")


def _restore_from_storage():
    """Rebuild the in-memory views from SQLite so history survives restarts."""
    for inc in storage.load_incidents():
        _incidents.append(inc)
        _failures.append(inc["failure"])
        _root_causes.append(inc["root_cause"])
        _resolutions.append(inc["resolution"])
        res = inc["resolution"]
        _metrics["total_failures"] += 1
        _metrics["auto_resolved" if res.get("success") else "escalated"] += 1
        f = inc["failure"]
        feedback_store.record(order_id=f["order_id"], action=res["action"],
                              result=res.get("result") or "", failure_type=f["failure_type"],
                              success=bool(res.get("success")))
    for lst in (_failures, _root_causes, _resolutions):
        del lst[:-500]
    if _incidents:
        print(f"  [storage] restored {len(_incidents)} incidents from {storage.DB_PATH}")


@asynccontextmanager
async def lifespan(app):
    _restore_from_storage()
    storage.audit("sentinel", "started", llm=llm.status().get("provider") or "rules")
    task = asyncio.create_task(_watch_loop())
    yield
    task.cancel()


app = FastAPI(title="OrderFlow Sentinel", version="2.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# ── Telemetry ingestion ───────────────────────────────────────────────────────

@app.post("/telemetry/event")
async def ingest_event(event: OrderEvent):
    """Called by every service. Records the event, learns baselines, detects failures."""
    collector.record(event)
    watcher.observe_event(event)

    cache = _order_data_cache.setdefault(event.order_id, {"order_id": event.order_id})
    for k in ("customer_id", "product_id", "quantity", "address"):
        if getattr(event, k):
            cache[k] = getattr(event, k)

    if event.event == "order_initiated":
        _metrics["total_orders"] += 1

    order_events = collector.get_order_events(event.order_id)
    failure = detector.inspect(event, order_events)
    if failure:
        await handle_failure(failure, order_events)
    return {"status": "received"}


# ── Dashboard API ─────────────────────────────────────────────────────────────

@app.get("/dashboard/metrics")
async def get_metrics():
    total_f = _metrics["total_failures"] or 1
    awaiting = sum(1 for i in _incidents
                   if not i["resolution"].get("success") and not i.get("operator"))
    return {
        **_metrics,
        "uptime_seconds": round(time.time() - _metrics["start_time"]),
        "auto_resolve_rate": round(_metrics["auto_resolved"] / total_f * 100, 1),
        "escalation_rate":   round(_metrics["escalated"] / total_f * 100, 1),
        "awaiting_operator": awaiting,
        "early_warnings":    len(watcher.warnings),
        "feedback_stats":    feedback_store.get_stats(),
        "llm":               llm.status(),
        "storage":           storage.stats(),
    }


@app.get("/dashboard/failures")
async def get_failures(limit: int = 20):
    return {"failures": list(reversed(_failures))[:limit]}


@app.get("/dashboard/resolutions")
async def get_resolutions(limit: int = 20):
    return {"resolutions": list(reversed(_resolutions))[:limit]}


@app.get("/dashboard/incidents")
async def get_incidents(limit: int = 500):
    """Failure + root cause + resolution (+ operator decision) per incident, newest first."""
    return {"incidents": list(reversed(_incidents))[:limit]}


@app.get("/dashboard/clusters")
async def get_clusters():
    """Correlated failures grouped into incidents (blast radius, active or not)."""
    return {"clusters": cluster(_failures)}


@app.get("/dashboard/warnings")
async def get_warnings(limit: int = 50):
    """Predicted SLA breaches raised before the breach happened."""
    return {"warnings": list(reversed(watcher.warnings))[:limit]}


@app.get("/dashboard/baselines")
async def get_baselines():
    """Learned normal processing time per stage, and the early-warning threshold."""
    return {"baselines": [b.to_dict() for b in watcher.baselines.values()]}


@app.get("/dashboard/audit")
async def get_audit(limit: int = 200, order_id: Optional[str] = None):
    return {"audit": storage.get_audit(limit, order_id)}


@app.get("/dashboard/root_causes")
async def get_root_causes(limit: int = 20):
    return {"root_causes": list(reversed(_root_causes))[:limit]}


@app.get("/dashboard/events")
async def get_events(limit: int = 30):
    return {"events": [e.model_dump() for e in collector.get_recent_events(limit)]}


@app.get("/dashboard/orders")
async def get_orders():
    order_ids = collector.get_active_orders(window_seconds=600)
    return {"orders": [collector.get_order_summary(oid) for oid in order_ids]}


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
    """All resolution policies — compliance transparency."""
    return {"policies": policy_engine.get_all_policies()}


@app.get("/dashboard/market")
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


@app.get("/health")
async def health():
    return {"service": "sentinel", "status": "ok", "llm": llm.status(), "storage": storage.stats()}


@app.get("/llm/status")
async def llm_status():
    """Which LLM provider diagnoses (or the rule engine), and call statistics."""
    return llm.status()


# ── Operator actions (authenticated) ──────────────────────────────────────────

class Decision(BaseModel):
    decision: str                 # "approve" | "resolve" | "reject"
    operator: str = "operator"
    note: str = ""


_ACTIONS = {
    ResolutionAction.RETRY.value:           retry_action,
    ResolutionAction.REROUTE.value:         reroute_action,
    ResolutionAction.ENRICH_RESUBMIT.value: enrich_action,
    ResolutionAction.TOKEN_REFRESH.value:   token_refresh_action,
    ResolutionAction.ALTERNATE_SOURCE.value: alternate_source_action,
    ResolutionAction.RESCHEDULE.value:      reschedule_action,
}


@app.post("/operator/incidents/{incident_id}/decision")
async def operator_decision(incident_id: int, body: Decision,
                            x_operator_key: Optional[str] = Header(None)):
    """
    Human-in-the-loop decision on an escalated incident.
      approve — run the suggested fix now (a retry, if the suggestion was "escalate")
      resolve — the operator fixed it outside Sentinel
      reject  — cancel the order
    Every decision is written to the audit trail and the feedback store.
    """
    _require_operator(x_operator_key)
    inc = next((i for i in _incidents if i.get("id") == incident_id), None)
    if inc is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    if body.decision not in ("approve", "resolve", "reject"):
        raise HTTPException(status_code=400, detail="decision must be approve, resolve or reject")
    if inc.get("operator"):
        raise HTTPException(status_code=409, detail="A decision was already recorded for this incident")

    f, rc = inc["failure"], inc["root_cause"]
    outcome, success = body.decision, body.decision != "reject"
    if body.decision == "approve":
        failure = DetectedFailure(**{k: v for k, v in f.items() if k in DetectedFailure.model_fields})
        suggested = rc.get("suggested_action")
        module = _ACTIONS.get(suggested, retry_action)
        order_data = _order_data_cache.get(f["order_id"], {"order_id": f["order_id"]})
        res = await module.execute(failure, order_data)
        success, outcome = res.success, res.result or res.description[:80]

    inc["operator"] = {"decision": body.decision, "by": body.operator, "note": body.note,
                       "at": time.time(), "outcome": outcome, "success": success}
    storage.update_incident(incident_id, inc)
    storage.audit(f"operator:{body.operator}", f"operator_{body.decision}", f["order_id"],
                  incident_id=incident_id, note=body.note, outcome=outcome, success=success)
    feedback_store.record(order_id=f["order_id"], action=f"operator_{body.decision}",
                          result=str(outcome), failure_type=f["failure_type"],
                          success=bool(success) and body.decision != "reject")
    return {"incident_id": incident_id, "operator": inc["operator"]}


@app.post("/reset")
async def reset_all(x_operator_key: Optional[str] = Header(None)):
    """Clear incidents, events and metrics (the audit trail is kept, and records the reset)."""
    _require_operator(x_operator_key)
    for lst in (_failures, _root_causes, _resolutions, _incidents):
        lst.clear()
    _order_data_cache.clear()
    _in_flight.clear()
    _handled.clear()
    collector._events.clear()
    collector._all_events.clear()
    feedback_store._records.clear()
    feedback_store._stats.clear()
    watcher.reset()
    storage.clear_incidents()
    for k in ("total_orders", "total_failures", "auto_resolved", "escalated"):
        _metrics[k] = 0
    _metrics["start_time"] = time.time()
    storage.audit("operator", "reset_all_data")
    return {"status": "reset", "message": "All data cleared"}


@app.post("/delete-order")
async def delete_order(payload: dict, x_operator_key: Optional[str] = Header(None)):
    """Remove a single order and all its associated data."""
    _require_operator(x_operator_key)
    order_id = payload.get("order_id")
    if not order_id:
        return {"error": "order_id required"}
    collector._events.pop(order_id, None)
    collector._all_events = [e for e in collector._all_events if e.order_id != order_id]

    global _failures, _root_causes, _resolutions, _incidents
    removed = [f for f in _failures if f.get("order_id") == order_id]
    _failures    = [f for f in _failures if f.get("order_id") != order_id]
    _root_causes = [r for r in _root_causes if r.get("order_id") != order_id]
    _resolutions = [r for r in _resolutions if r.get("order_id") != order_id]
    _incidents   = [i for i in _incidents if i["failure"].get("order_id") != order_id]
    _metrics["total_failures"] = max(0, _metrics["total_failures"] - len(removed))
    _order_data_cache.pop(order_id, None)
    storage.delete_order(order_id)
    storage.audit("operator", "order_deleted", order_id)
    return {"deleted": order_id, "failures_removed": len(removed)}


# ── Proxy endpoints (dashboard talks only to port 9000) ───────────────────────

import httpx as _httpx
from simulator.config import INJECTOR_URL, SERVICE_URLS


@app.post("/proxy/order")
async def proxy_order(payload: dict):
    """Forward an order to the API Gateway."""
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
            storage.audit("operator", "fault_injected", scenario=scenario)
            return r.json()
    except Exception as e:
        return {"error": str(e)}


@app.post("/proxy/clear_all")
async def proxy_clear_all():
    try:
        async with _httpx.AsyncClient(timeout=5.0) as client:
            r = await client.post(f"{INJECTOR_URL}/clear_all")
            storage.audit("operator", "faults_cleared")
            return r.json()
    except Exception as e:
        return {"error": str(e)}


# ── Scenario walkthroughs (dashboard "Scenarios" tab) ─────────────────────────
# Each run sends a real order through the simulated pipeline with the
# scenario's fault switched on, then switches it off again. One at a time,
# so two walkthroughs never share a fault.

from sentinel.scenarios import SCENARIOS, BY_ID as _SCENARIOS_BY_ID, DEFAULT_ORDER

_scenario_run = {"busy": False, "order_id": None, "scenario": None,
                 "started": None, "finished": None}


@app.get("/scenarios")
async def list_scenarios():
    return {"scenarios": SCENARIOS}


async def _drive_scenario(s: dict, order: dict):
    try:
        async with _httpx.AsyncClient(timeout=10.0) as client:
            await client.post(f"{INJECTOR_URL}/clear_all")
            # An early warning needs a learned baseline: send a few normal
            # orders first if Sentinel has not yet seen enough for this stage
            if s.get("warmup"):
                base = watcher.baselines.get(s["stage"])
                need = max(0, base.MIN_SAMPLES - base.n) if base else 0
                if need:
                    _scenario_run["phase"] = f"warming up: {need} normal orders so Sentinel learns normal timing"
                for i in range(need):
                    try:
                        await client.post(f"{SERVICE_URLS['api_gateway']}/order", timeout=30.0,
                                          json={**DEFAULT_ORDER, "order_id": f"{order['order_id']}-WARMUP{i + 1}"})
                    except Exception:
                        pass
            _scenario_run["phase"] = "order"
            if s.get("fault"):
                await client.post(f"{INJECTOR_URL}/inject/{s['fault']}",
                                  params={"rate": 1.0,
                                          "transient": "true" if s.get("transient") else "false"})
            try:
                await client.post(f"{SERVICE_URLS['api_gateway']}/order", json=order, timeout=60.0)
            except Exception:
                pass                          # failures are what the walkthrough is about
            await asyncio.sleep(1.0)
    finally:
        try:
            async with _httpx.AsyncClient(timeout=5.0) as client:
                await client.post(f"{INJECTOR_URL}/clear_all")
        except Exception:
            pass
        _scenario_run.update(busy=False, finished=time.time())


@app.post("/scenarios/{scenario_id}/run")
async def run_scenario(scenario_id: str):
    s = _SCENARIOS_BY_ID.get(scenario_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Unknown scenario")
    if _scenario_run["busy"]:
        raise HTTPException(status_code=409, detail="Another scenario is still running")
    tag = scenario_id.upper().replace("_", "-")[:12]
    order_id = f"SCN-{tag}-{time.strftime('%H%M%S')}"
    order = {**DEFAULT_ORDER, **s.get("order", {}), "order_id": order_id}
    _scenario_run.update(busy=True, order_id=order_id, scenario=scenario_id,
                         started=time.time(), finished=None, phase="starting")
    storage.audit("operator", "scenario_run", order_id, scenario=scenario_id, fault=s.get("fault"))
    asyncio.create_task(_drive_scenario(s, order))
    return {"order_id": order_id, "scenario": scenario_id, "order": order}


@app.get("/scenarios/runs/{order_id}")
async def scenario_status(order_id: str):
    """Everything Sentinel knows about one walkthrough order, for the live view."""
    events = collector.get_order_events(order_id)
    done = [i for i in _incidents if i["failure"]["order_id"] == order_id]
    return {
        "order_id": order_id,
        "running": _scenario_run["busy"] and _scenario_run["order_id"] == order_id,
        "phase": _scenario_run.get("phase") if _scenario_run["order_id"] == order_id else None,
        "events": [e.model_dump(exclude_none=True, exclude={"downstream_result"}) for e in events],
        "incidents": done + list(_in_flight.get(order_id, [])),
        "warnings": [w for w in watcher.warnings if w["order_id"] == order_id],
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("sentinel.api:app", host="0.0.0.0", port=9000, reload=False)
