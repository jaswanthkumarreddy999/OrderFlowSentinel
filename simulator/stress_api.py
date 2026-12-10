# simulator/stress_api.py
# The Stress Lab behind the dashboard's "Stress Test" tab. Part of the demo
# environment, not of Sentinel: it sends orders in waves, with several faults on
# at once (chosen, or picked at random for every wave), and after each wave scores
# Sentinel against the services' own failure logs. Wave by wave it shows whether
# Sentinel gets better as it sees more orders: faster diagnosis (one AI answer
# reused for the same failure), fewer AI calls, retries it learned to skip, and
# stage timings it learned for early warnings. Served by the fault injector (:8010).

import asyncio
import random
import time
from typing import List, Optional

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from evaluation.scoring import score
from simulator.config import (FAULTABLE_SERVICES, INJECTOR_URL, PRODUCT_PRICES, SENTINEL_URL,
                              SERVICE_URLS)

router = APIRouter(tags=["stress"])

CLEAN = ["12 MG Road, Mumbai 400001", "45 Connaught Place, Delhi 110001",
         "7 Brigade Road, Bangalore 560001", "21 Anna Salai, Chennai 600002"]
WRONG_PINCODE = ["123 Main St, Nellore, 400001", "9 Temple Road, Tirupati, 110001",
                 "5 Station Road, Vijayawada, 560001"]
PRODUCTS = ["PROD_001", "PROD_002", "PROD_003"]
# Every order gets its own customer (CUST_004-9999, all with high credit limits):
# the same customer ordering the same product twice within minutes is what
# Sentinel treats as a duplicate submission, so shared customers would fake those.
FIRST_CUSTOMER, LAST_CUSTOMER = 4, 9999
# Faults the random mode draws from by default: the ones Sentinel can work on
# without waiting minutes (no slow-stage faults) or needing a set-up first order
DEFAULT_POOL = ["payment_504", "payment_500", "payment_401", "payment_lost_response",
                "inventory_503", "inventory_429", "inventory_stockout", "oms_500",
                "provisioning_504", "provisioning_address", "provisioning_no_engineer",
                "provisioning_no_courier", "notification_500"]
MAX_ORDERS = 2000
MAX_AT_ONCE = 1000


class FaultPick(BaseModel):
    id: str
    rate: float = Field(0.5, ge=0.05, le=1.0)


class StressConfig(BaseModel):
    orders: int = Field(40, ge=1, le=MAX_ORDERS)
    per_wave: int = Field(10, ge=1, le=MAX_AT_ONCE)  # orders sent together; faults change per wave
    mode: str = "fixed"                             # "fixed" | "random"
    faults: List[FaultPick] = []                    # fixed mode: on for every wave
    pool: List[str] = []                            # random mode: faults to draw from
    min_faults: int = Field(1, ge=0, le=5)          # random mode: faults on at once, per wave
    max_faults: int = Field(3, ge=0, le=5)
    min_rate: float = Field(0.2, ge=0.05, le=1.0)
    max_rate: float = Field(0.6, ge=0.05, le=1.0)
    wrong_pincode_pct: int = Field(0, ge=0, le=100)  # orders with a real wrong pincode
    gap_s: float = Field(1.0, ge=0, le=30)          # pause between waves
    seed: Optional[int] = None


_run: dict = {"running": False}
_task: Optional[asyncio.Task] = None


def _catalogue() -> dict:
    from simulator.fault_injector import SCENARIOS   # imported late: the injector imports us
    return SCENARIOS


def plan_wave(cfg: StressConfig, rng: random.Random) -> List[dict]:
    """The faults to switch on for one wave: at most one per service."""
    cat = _catalogue()
    if cfg.mode == "random":
        pool = [f for f in (cfg.pool or DEFAULT_POOL) if f in cat]
        by_svc: dict = {}
        for f in pool:
            by_svc.setdefault(cat[f]["service"], []).append(f)
        lo, hi = sorted((cfg.min_faults, cfg.max_faults))
        k = min(rng.randint(lo, hi), len(by_svc))
        lo_r, hi_r = sorted((cfg.min_rate, cfg.max_rate))
        return [{"id": rng.choice(by_svc[svc]), "service": svc,
                 "rate": round(rng.uniform(lo_r, hi_r) * 20) / 20 or 0.05}
                for svc in rng.sample(sorted(by_svc), k)]
    picked: dict = {}
    for f in cfg.faults:
        if f.id in cat:
            picked[cat[f.id]["service"]] = {"id": f.id, "service": cat[f.id]["service"],
                                            "rate": f.rate}
    return list(picked.values())


def customer_for(run_id: str, index: int) -> str:
    """A different customer for each order of a run (up to 9,996 orders)."""
    span = LAST_CUSTOMER - FIRST_CUSTOMER + 1
    start = int(run_id) % span if run_id.isdigit() else 0
    return f"CUST_{FIRST_CUSTOMER + (start + index) % span:03d}"


def wave_orders(run_id: str, w: int, n: int, cfg: StressConfig, rng: random.Random) -> List[dict]:
    out = []
    for i in range(n):
        bad = rng.random() * 100 < cfg.wrong_pincode_pct
        out.append({"order_id": f"LAB{run_id}-W{w:02d}-{i:03d}",
                    "customer_id": customer_for(run_id, (w - 1) * cfg.per_wave + i),
                    "product_id": PRODUCTS[(i + w) % 3],
                    "quantity": 1, "address": rng.choice(WRONG_PINCODE if bad else CLEAN)})
    return out


async def _settle(client: httpx.AsyncClient, timeout: float = 90.0):
    # A big wave takes longer to work through: allow more time for more orders
    """Wait until Sentinel has finished handling everything in flight."""
    start, quiet_since = time.time(), None
    while time.time() - start < timeout:
        try:
            busy = (await client.get(f"{SENTINEL_URL}/dashboard/metrics")).json().get("in_flight", 0)
        except Exception:
            busy = 0
        if busy:
            quiet_since = None
        elif quiet_since is None:
            quiet_since = time.time()
        elif time.time() - quiet_since >= 1.5:
            return
        await asyncio.sleep(0.4)


async def _snapshot(client: httpx.AsyncClient) -> dict:
    """What Sentinel has learned so far: stage timings and fixes it stopped."""
    snap = {"stages_learned": None, "stopped_fixes": []}
    try:
        b = (await client.get(f"{SENTINEL_URL}/dashboard/baselines")).json()["baselines"]
        snap["stages_learned"] = sum(1 for x in b if x.get("learned"))
        fb = (await client.get(f"{SENTINEL_URL}/dashboard/feedback")).json()
        snap["stopped_fixes"] = [f"{x['action']} · {x['service']} {x['error_code'] or x['failure_type']}"
                                 for x in fb.get("learning", []) if x.get("stopped")]
    except Exception:
        pass
    return snap


async def _drive(cfg: StressConfig):
    rng = random.Random(cfg.seed)
    n_waves = -(-cfg.orders // cfg.per_wave)
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            await client.post(f"{INJECTOR_URL}/clear_all")
            for svc in FAULTABLE_SERVICES + ["inventory_fallback"]:
                try:
                    await client.post(f"{SERVICE_URLS[svc]}/truth/clear")
                except Exception:
                    pass
            for w in range(1, n_waves + 1):
                if _run.get("stop"):
                    _run["phase"] = "stopped"
                    break
                faults = plan_wave(cfg, rng)
                size = min(cfg.per_wave, cfg.orders - _run["sent"])
                orders = wave_orders(_run["id"], w, size, cfg, rng)
                wave = {"n": w, "faults": faults, "orders": [o["order_id"] for o in orders],
                        "values": {o["order_id"]: PRODUCT_PRICES.get(o["product_id"], 0.0)
                                   * o["quantity"] for o in orders},
                        "started": time.time()}
                _run["waves"].append(wave)
                _run["phase"] = f"wave {w} of {n_waves}: switching faults"
                await client.post(f"{INJECTOR_URL}/clear_all")
                for f in faults:
                    await client.post(f"{INJECTOR_URL}/inject/{f['id']}",
                                      params={"rate": f["rate"], "seed": rng.randint(1, 10**6)})
                _run["phase"] = f"wave {w} of {n_waves}: {size} orders at once"

                wave["not_accepted"] = 0

                async def place(c, o):
                    # Failures inside the pipeline are what the test is about; an order
                    # the gateway never took in is a problem with the test bench
                    try:
                        r = await c.post(f"{SERVICE_URLS['api_gateway']}/order", json=o)
                        if r.status_code >= 500 and "order_id" not in r.text:
                            wave["not_accepted"] += 1
                    except Exception:
                        wave["not_accepted"] += 1
                # Its own client with room for the whole wave, so "at once" means at once
                async with httpx.AsyncClient(timeout=300.0, limits=httpx.Limits(
                        max_connections=size, max_keepalive_connections=min(size, 100))) as burst:
                    t_send = time.time()
                    await asyncio.gather(*[place(burst, o) for o in orders])
                    wave["send_s"] = round(time.time() - t_send, 2)
                _run["sent"] += size
                _run["phase"] = f"wave {w} of {n_waves}: Sentinel is handling the failures"
                await _settle(client, timeout=90.0 + size * 0.3)
                wave["settled"] = time.time()
                wave["learned"] = await _snapshot(client)
                if w < n_waves and cfg.gap_s:
                    await asyncio.sleep(cfg.gap_s)
            await client.post(f"{INJECTOR_URL}/clear_all")
            if _run["phase"] != "stopped":
                _run["phase"] = "finished"
    except Exception as e:                       # report it on the page, never crash the injector
        _run["phase"] = f"error: {type(e).__name__}: {e}"
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(f"{INJECTOR_URL}/clear_all")
        except Exception:
            pass
    finally:
        _run.update(running=False, finished=time.time())


@router.get("/stress/catalogue")
async def catalogue():
    cat = _catalogue()
    return {"faults": [{"id": k, "service": v["service"], "description": v["description"]}
                       for k, v in cat.items()],
            "default_pool": DEFAULT_POOL, "max_orders": MAX_ORDERS, "max_at_once": MAX_AT_ONCE}


@router.post("/stress/start")
async def start(cfg: StressConfig):
    global _task
    from simulator.demo_api import _run as demo_run
    if _run.get("running"):
        raise HTTPException(status_code=409, detail="A stress run is already going")
    if demo_run.get("busy"):
        raise HTTPException(status_code=409, detail="A scenario walkthrough is running")
    if cfg.mode == "fixed" and not cfg.faults:
        raise HTTPException(status_code=400, detail="Pick at least one fault, or use random mode")
    run_id = time.strftime("%H%M%S")
    _run.clear()
    _run.update(id=run_id, running=True, stop=False, config=cfg.model_dump(), sent=0,
                total=cfg.orders, waves=[], started=time.time(), finished=None,
                phase="starting", last=None)
    _task = asyncio.create_task(_drive(cfg))
    return {"run_id": run_id, "waves": -(-cfg.orders // cfg.per_wave)}


@router.post("/stress/stop")
async def stop():
    if _run.get("running"):
        _run["stop"] = True
        _run["phase"] = "stopping after this wave"
    return {"stopping": bool(_run.get("running"))}


def wave_stats(wave: dict, incidents: List[dict], truth: List[dict], activated: set,
               seen_questions: set, approvals: Optional[set] = None) -> dict:
    """How Sentinel did on one wave, scored against the services' own failure log."""
    ids = set(wave["orders"])
    inc = [i for i in incidents if i["failure"]["order_id"] in ids]
    tru = [t for t in truth if t["order_id"] in ids]
    sc = score(tru, inc)
    rcs = [i.get("root_cause") or {} for i in inc]
    handle = [i["resolution"]["timestamp"] - i["failure"]["detected_at"] for i in inc
              if (i.get("resolution") or {}).get("timestamp") and i["failure"].get("detected_at")]
    diag = [i["diagnosis_s"] for i in inc if i.get("diagnosis_s") is not None]
    # The YES/NO questions these orders are waiting on (not the customer messages
    # sent alongside); a grouped question counts once however many orders it holds
    questions = {n for i in inc if (i.get("resolution") or {}).get("level") == "ask"
                 for n in i["resolution"].get("notifications") or []
                 if approvals is None or n in approvals}
    new_q = questions - seen_questions
    seen_questions |= questions
    ai_calls = sum(1 for r in rcs if r.get("source") not in (None, "rules")
                   and not r.get("cached") and not r.get("replayed"))
    # Orders a failure stopped (not a slow stage, not a duplicate copy): without
    # Sentinel each waits for a person to notice it. Saved = activated anyway.
    stopped = {i["failure"]["order_id"] for i in inc if i["failure"].get("failure_type") != "delay"}
    stopped -= {i["failure"]["order_id"] for i in inc
                if (i.get("resolution") or {}).get("action") == "close_duplicate"}
    values = wave.get("values") or {}
    saved = stopped & activated
    reused = sum(1 for r in rcs if r.get("cached") or r.get("replayed"))
    return {
        "n": wave["n"], "faults": wave["faults"], "orders": len(ids),
        "completed": len(ids & activated), "failures": sc["ground_truth_failures"],
        "caught": sum(p["tp"] for p in sc["detection"]["per_type"].values()),
        "recall_pct": sc["detection"]["recall_pct"], "precision_pct": sc["detection"]["precision_pct"],
        "diagnosis_correct_pct": sc["root_cause_accuracy_pct"],
        "fixed": sum(1 for i in inc if (i.get("resolution") or {}).get("success")
                     and i["resolution"].get("level") != "ask"),
        "asked": sum(1 for i in inc if (i.get("resolution") or {}).get("level") == "ask"),
        "new_questions": len(new_q),
        "unsafe": sc["false_auto_actions"],
        "skipped_retries": sum(1 for i in inc if (i.get("policy") or {}).get("policy_id") == "learned"),
        "ai_calls": ai_calls, "reused": reused,
        "rules": sum(1 for r in rcs if r.get("source") == "rules"),
        "orders_at_risk": len(stopped), "orders_saved": len(saved),
        "value_at_risk": round(sum(values.get(o, 0.0) for o in stopped), 2),
        "value_saved": round(sum(values.get(o, 0.0) for o in saved), 2),
        "send_s": wave.get("send_s"), "not_accepted": wave.get("not_accepted", 0),
        "diagnosis_ms": round(sum(diag) / len(diag) * 1000) if diag else None,
        "handle_s": round(sum(handle) / len(handle), 2) if handle else None,
        "learned": wave.get("learned"),
        "settled": bool(wave.get("settled")),
    }


@router.get("/stress/status")
async def status():
    if not _run.get("id"):
        return {"running": False, "waves": []}
    incidents, truth, activated, dup, approvals = [], [], set(), [], set()
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            incidents = (await client.get(f"{SENTINEL_URL}/dashboard/incidents",
                                          params={"limit": 5000})).json()["incidents"]
            activated = {o["order_id"] for o in (await client.get(
                f"{SENTINEL_URL}/dashboard/orders")).json()["orders"] if o.get("activated")}
            approvals = {n["id"] for n in (await client.get(
                f"{SENTINEL_URL}/notifications", params={"limit": 5000})).json()["notifications"]
                if n.get("kind") == "approval"}
        except Exception:
            pass
        for svc in FAULTABLE_SERVICES + ["inventory_fallback"]:
            try:
                truth.extend((await client.get(f"{SERVICE_URLS[svc]}/truth")).json().get("entries", []))
            except Exception:
                pass
        try:
            dup = (await client.get(f"{SERVICE_URLS['payment']}/ledger")).json()["duplicate_charged_orders"]
        except Exception:
            pass
    seen: set = set()
    waves = [wave_stats(w, incidents, truth, activated, seen, approvals) for w in _run["waves"]]
    mine = {o for w in _run["waves"] for o in w["orders"]}
    tot = {k: sum((w[k] or 0) for w in waves) for k in
           ("orders", "completed", "failures", "caught", "fixed", "asked", "new_questions",
            "unsafe", "skipped_retries", "ai_calls", "reused", "rules", "orders_at_risk",
            "orders_saved", "value_at_risk", "value_saved", "not_accepted")}
    tot["value_at_risk"] = round(tot["value_at_risk"], 2)
    tot["value_saved"] = round(tot["value_saved"], 2)
    tot["double_charged"] = len([o for o in dup if o in mine])
    result = {"run_id": _run["id"], "running": _run["running"], "phase": _run["phase"],
              "sent": _run["sent"], "total": _run["total"], "config": _run["config"],
              "started": _run["started"], "finished": _run.get("finished"),
              "waves": waves, "totals": tot}
    # The scores are worked out from Sentinel's live data. If that is cleared after a
    # run (Clear data), keep showing the run's last scores rather than zeros
    last = _run.get("last")
    if tot["caught"] == 0 and last and last["totals"]["caught"] > 0:
        return {**last, "running": _run["running"], "phase": _run["phase"], "kept": True}
    if tot["caught"] > 0:
        _run["last"] = result
    return result
