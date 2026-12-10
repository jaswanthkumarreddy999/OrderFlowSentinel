# simulator/fault_injector.py
# Fault Injector — inject / clear failures in any service via CLI or API,
# and collect the ground-truth log of failures the services really produced.

import httpx
from typing import Optional
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from simulator.config import SERVICE_URLS, FAULTABLE_SERVICES
from simulator.demo_api import router as demo_router
from simulator.stress_api import router as stress_router

app = FastAPI(title="Fault Injector")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(demo_router)   # live scenario walkthroughs for the dashboard
app.include_router(stress_router) # the Stress Lab: many orders, several faults at once

# All injectable fault scenarios
SCENARIOS = {
    "payment_504": {
        "service": "payment",
        "fault": {"type": "504"},
        "description": "Payment gateway timeout (HTTP 504)"
    },
    "payment_500": {
        "service": "payment",
        "fault": {"type": "500"},
        "description": "Payment internal server error (HTTP 500)"
    },
    "inventory_503": {
        "service": "inventory",
        "fault": {"type": "503"},
        "description": "Inventory service unavailable (HTTP 503)"
    },
    "inventory_429": {
        "service": "inventory",
        "fault": {"type": "429"},
        "description": "Inventory rate limit exceeded (HTTP 429)"
    },
    "provisioning_address": {
        "service": "provisioning",
        "fault": {"type": "address_reject"},
        "description": "Provisioning rejects order — address validation failure"
    },
    "provisioning_504": {
        "service": "provisioning",
        "fault": {"type": "504"},
        "description": "Provisioning/activation gateway timeout (HTTP 504)"
    },
    "oms_delay": {
        "service": "oms",
        "fault": {"type": "delay"},
        "description": "OMS processing delay — SLA breach"
    },
    "payment_delay": {
        "service": "payment",
        "fault": {"type": "delay"},
        "description": "Payment processing delay — SLA breach"
    },
    "oms_500": {
        "service": "oms",
        "fault": {"type": "500"},
        "description": "OMS internal error (HTTP 500)"
    },
    "payment_credit": {
        "service": "payment",
        "fault": {"type": "credit"},
        "description": "Payment rejects order — customer credit limit exceeded"
    },
    "payment_lost_response": {
        "service": "payment",
        "fault": {"type": "lost_response"},
        "description": "Payment charges the card but the response is lost (HTTP 504) — "
                       "a retry must not charge twice"
    },
    "payment_401": {
        "service": "payment",
        "fault": {"type": "401"},
        "description": "Payment rejects calls — service access token expired (HTTP 401)"
    },
    "provisioning_delay": {
        "service": "provisioning",
        "fault": {"type": "delay"},
        "description": "Provisioning hangs mid-activation — SLA breach (stuck order)"
    },
    "inventory_stockout": {
        "service": "inventory",
        "fault": {"type": "stockout"},
        "description": "Item sold out at the nearest warehouse — another warehouse still has it"
    },
    "provisioning_no_engineer": {
        "service": "provisioning",
        "fault": {"type": "no_engineer"},
        "description": "No field engineer free for the booked installation slot"
    },
    "provisioning_no_courier": {
        "service": "provisioning",
        "fault": {"type": "no_courier"},
        "description": "No courier before the promised date — a later pickup is available"
    },
    "provisioning_no_courier_week": {
        "service": "provisioning",
        "fault": {"type": "no_courier_week"},
        "description": "No courier for the whole week — the order must be cancelled and refunded"
    },
    "oms_duplicate": {
        "service": "oms",
        "fault": {"type": "reject"},
        "description": "Customer double-submitted — OMS rejects the order as a duplicate"
    },
    "payment_unknown_422": {
        "service": "payment",
        "fault": {"type": "422"},
        "description": "A new error nobody planned for: payment rejects with HTTP 422 after "
                       "an overnight API change"
    },
    "notification_500": {
        "service": "notification",
        "fault": {"type": "500"},
        "description": "Notification service crash (HTTP 500)"
    },
}


@app.get("/scenarios")
async def list_scenarios():
    return {"scenarios": {k: v["description"] for k, v in SCENARIOS.items()}}


@app.post("/inject/{scenario_name}")
async def inject(scenario_name: str, rate: float = 1.0, seed: Optional[int] = None,
                 transient: bool = False):
    """
    rate      : probability the fault fires per request (1.0 = persistent outage,
                e.g. 0.5 = flaky backend where retries can succeed)
    seed      : optional RNG seed for reproducible evaluation runs
    transient : a one-off blip — the original request fails, recovery attempts get through
    """
    if scenario_name not in SCENARIOS:
        return {"error": f"Unknown scenario. Available: {list(SCENARIOS.keys())}"}
    s = SCENARIOS[scenario_name]
    url = f"{SERVICE_URLS[s['service']]}/fault"
    payload = {**s["fault"], "rate": rate, "seed": seed, "transient": transient}
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json=payload)
    return {"injected": scenario_name, "description": s["description"],
            "rate": rate, "transient": transient, "response": resp.json()}


@app.post("/clear/{service_name}")
async def clear_fault(service_name: str):
    if service_name not in SERVICE_URLS:
        return {"error": f"Unknown service: {service_name}"}
    url = f"{SERVICE_URLS[service_name]}/fault"
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json={"type": None})
    return {"cleared": service_name, "response": resp.json()}


@app.post("/clear_all")
async def clear_all():
    results = {}
    async with httpx.AsyncClient() as client:
        for svc in FAULTABLE_SERVICES + ["inventory_fallback"]:
            try:
                await client.post(f"{SERVICE_URLS[svc]}/fault", json={"type": None})
                results[svc] = "cleared"
            except Exception:
                results[svc] = "unreachable"
    return {"cleared_all": results}


@app.get("/truth")
async def get_truth():
    """Ground truth: every failure each service actually produced."""
    entries, unreachable = [], []
    async with httpx.AsyncClient(timeout=5.0) as client:
        for svc in FAULTABLE_SERVICES + ["inventory_fallback"]:
            try:
                r = await client.get(f"{SERVICE_URLS[svc]}/truth")
                entries.extend(r.json().get("entries", []))
            except Exception:
                unreachable.append(svc)
    entries.sort(key=lambda e: e["onset"])
    return {"entries": entries, "unreachable": unreachable}


@app.post("/truth/clear")
async def clear_truth():
    async with httpx.AsyncClient(timeout=5.0) as client:
        for svc in FAULTABLE_SERVICES + ["inventory_fallback"]:
            try:
                await client.post(f"{SERVICE_URLS[svc]}/truth/clear")
            except Exception:
                pass
    return {"cleared": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("simulator.fault_injector:app",
                host="0.0.0.0", port=8010, reload=False)
