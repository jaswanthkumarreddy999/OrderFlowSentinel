# simulator/demo_api.py
# Live scenario walkthroughs for the dashboard's Scenarios tab. Part of the
# demo environment, not of Sentinel: it switches a fault on, sends a real
# order through the gateway, then switches the fault off. Served by the fault
# injector (port 8010). Sentinel learns about the order only from telemetry,
# and the walkthrough reads Sentinel's view through its public timeline API.

import asyncio
import time

import httpx
from fastapi import APIRouter, HTTPException

from simulator.config import INJECTOR_URL, SENTINEL_URL, SERVICE_URLS
from simulator.scenarios import BY_ID, DEFAULT_ORDER, SCENARIOS

router = APIRouter(tags=["demo"])

# One walkthrough at a time, so two never share a fault
_run = {"busy": False, "order_id": None, "scenario": None,
        "started": None, "finished": None, "phase": None}


@router.get("/scenarios")
async def list_scenarios():
    return {"scenarios": SCENARIOS}


WARMUP_SAMPLES = 5   # healthy runs Sentinel needs before it trusts a learned baseline


async def _warmup_needed(client: httpx.AsyncClient, stage: str) -> int:
    """How many normal orders to send so Sentinel has learned this stage's timing."""
    try:
        r = await client.get(f"{SENTINEL_URL}/dashboard/baselines")
        for b in r.json().get("baselines", []):
            if b["service"] == stage:
                return 0 if b["learned"] else max(0, WARMUP_SAMPLES - b["samples"])
    except Exception:
        pass
    return 0


async def _drive(s: dict, order: dict):
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(f"{INJECTOR_URL}/clear_all")
            # An early warning needs a learned baseline: send a few normal
            # orders first if Sentinel has not yet seen enough for this stage
            if s.get("warmup"):
                need = await _warmup_needed(client, s["stage"])
                if need:
                    _run["phase"] = f"warming up: {need} normal orders so Sentinel learns normal timing"
                for i in range(need):
                    try:
                        await client.post(f"{SERVICE_URLS['api_gateway']}/order", timeout=30.0,
                                          json={**DEFAULT_ORDER, "order_id": f"{order['order_id']}-WARMUP{i + 1}"})
                    except Exception:
                        pass
            # A double submission needs the first, genuine order to exist
            if s.get("pre_order"):
                _run["phase"] = "the customer places the order (first click)"
                try:
                    await client.post(f"{SERVICE_URLS['api_gateway']}/order", timeout=30.0,
                                      json={**order, "order_id": f"{order['order_id']}-FIRST"})
                except Exception:
                    pass
            _run["phase"] = "order"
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
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(f"{INJECTOR_URL}/clear_all")
        except Exception:
            pass
        _run.update(busy=False, finished=time.time())


@router.post("/scenarios/{scenario_id}/run")
async def run_scenario(scenario_id: str):
    s = BY_ID.get(scenario_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Unknown scenario")
    if _run["busy"]:
        raise HTTPException(status_code=409, detail="Another scenario is still running")
    tag = scenario_id.upper().replace("_", "-")[:12]
    order_id = f"SCN-{tag}-{time.strftime('%H%M%S')}"
    order = {**DEFAULT_ORDER, **s.get("order", {}), "order_id": order_id}
    _run.update(busy=True, order_id=order_id, scenario=scenario_id,
                started=time.time(), finished=None, phase="starting")
    asyncio.create_task(_drive(s, order))
    return {"order_id": order_id, "scenario": scenario_id, "order": order}


@router.get("/scenarios/runs/{order_id}")
async def run_status(order_id: str):
    """The run's progress plus Sentinel's own view of the order, for the live walkthrough."""
    view = {"events": [], "incidents": [], "warnings": []}
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            view = (await client.get(f"{SENTINEL_URL}/orders/{order_id}/timeline")).json()
    except Exception:
        pass
    mine = _run["order_id"] == order_id
    return {**view, "order_id": order_id,
            "running": _run["busy"] and mine,
            "phase": _run["phase"] if mine else None}
