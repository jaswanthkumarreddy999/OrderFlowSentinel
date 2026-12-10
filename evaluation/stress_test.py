"""
evaluation/stress_test.py — several faults at once, many orders at once.

Prerequisite: all services running (`py run.py` in another terminal).

    py -m evaluation.stress_test                  # all rounds
    py -m evaluation.stress_test R3_outage_plus_flaky_waves

Each round puts a fault on several services at the same time (one per service),
sends orders concurrently, waits for Sentinel to settle, and scores it against
the services' own failure logs: detection, diagnosis, unsafe actions, double
charges, questions asked, what it learned and the business impact.
Writes evaluation/results/stress_<timestamp>.json (not tracked in git).
"""
import asyncio
import json
import os
import statistics
import sys
import time
from datetime import datetime

import httpx
from evaluation.scoring import score
from evaluation.run_eval import wait_until_settled, CLEAN_ADDRESSES, FIXABLE_ADDRESSES
from simulator.config import SERVICE_URLS, SENTINEL_URL, INJECTOR_URL
from sentinel.config import operator_key

KEY = {"X-Operator-Key": operator_key()}
PRODUCTS, CUSTOMERS = ["PROD_001", "PROD_002", "PROD_003"], ["CUST_001", "CUST_002", "CUST_003"]

# name: (faults [(fault, rate)], orders, waves, seconds between waves, address pool)
ROUNDS = {
    "R1_five_flaky": ([("oms_500", .3), ("inventory_503", .3), ("payment_504", .3),
                       ("provisioning_504", .3), ("notification_500", .3)], 40, 1, 0, CLEAN_ADDRESSES),
    "R2_mixed_with_rejections": ([("inventory_429", 1.0), ("payment_500", .4),
                                  ("provisioning_address", .4), ("notification_500", .4)],
                                 60, 1, 0, CLEAN_ADDRESSES + FIXABLE_ADDRESSES),
    "R3_outage_plus_flaky_waves": ([("payment_504", 1.0), ("inventory_503", .3),
                                    ("notification_500", .4)], 40, 4, 12, CLEAN_ADDRESSES),
    "R4_burst_150": ([("oms_500", .2), ("inventory_503", .2), ("payment_500", .2),
                      ("provisioning_504", .2)], 150, 1, 0, CLEAN_ADDRESSES),
}


async def j(client, method, url, **kw):
    r = await client.request(method, url, **kw)
    r.raise_for_status()
    return r.json()


async def run_round(client, name, faults, n, waves, gap, addresses):
    await j(client, "POST", f"{SENTINEL_URL}/reset", headers=KEY)
    await j(client, "POST", f"{INJECTOR_URL}/clear_all")
    await j(client, "POST", f"{INJECTOR_URL}/truth/clear")
    for f, rate in faults:
        await j(client, "POST", f"{INJECTOR_URL}/inject/{f}", params={"rate": rate, "seed": 11})
    orders = [{"order_id": f"ST-{name[:2]}-{i:03d}", "customer_id": CUSTOMERS[i % 3],
               "product_id": PRODUCTS[i % 3], "quantity": 1,
               "address": addresses[i % len(addresses)]} for i in range(n)]
    per_wave = (n + waves - 1) // waves
    t0, lat, errs = time.time(), [], 0

    async def place(o):
        nonlocal errs
        s = time.time()
        try:
            r = await client.post(f"{SERVICE_URLS['api_gateway']}/order", json=o, timeout=120)
            if r.status_code >= 500:
                errs += 1
        except Exception:
            errs += 1
        lat.append(time.time() - s)

    for w in range(waves):
        batch = orders[w * per_wave:(w + 1) * per_wave]
        await asyncio.gather(*[place(o) for o in batch])
        if w < waves - 1:
            await asyncio.sleep(gap)
    await wait_until_settled(client, quiet_for=5, timeout=240)
    elapsed = time.time() - t0
    await j(client, "POST", f"{INJECTOR_URL}/clear_all")

    ids = {o["order_id"] for o in orders}
    truth = [t for t in (await j(client, "GET", f"{INJECTOR_URL}/truth"))["entries"] if t["order_id"] in ids]
    inc = [i for i in (await j(client, "GET", f"{SENTINEL_URL}/dashboard/incidents?limit=5000"))["incidents"]
           if i["failure"]["order_id"] in ids]
    warn = [w for w in (await j(client, "GET", f"{SENTINEL_URL}/dashboard/warnings?limit=1000"))["warnings"]
            if w["order_id"] in ids]
    ledger = await j(client, "GET", f"{SERVICE_URLS['payment']}/ledger")
    impact = await j(client, "GET", f"{SENTINEL_URL}/dashboard/impact")
    fb = await j(client, "GET", f"{SENTINEL_URL}/dashboard/feedback")
    metrics = await j(client, "GET", f"{SENTINEL_URL}/dashboard/metrics")
    notes = (await j(client, "GET", f"{SENTINEL_URL}/notifications?limit=2000"))["notifications"]
    orders_s = (await j(client, "GET", f"{SENTINEL_URL}/dashboard/orders"))["orders"]
    sc = score(truth, inc, warn)
    src = {}
    for i in inc:
        s_ = (i["root_cause"] or {}).get("source", "?")
        src[s_] = src.get(s_, 0) + 1
    asks = [x for x in notes if x.get("kind") == "approval" and x["order_id"] in ids]
    per_order = {}
    for i in inc:
        per_order.setdefault(i["failure"]["order_id"], set()).add(i["failure"]["service"])
    return {
        "round": name, "faults": faults, "orders": n, "gateway_errors": errs,
        "activated": sum(1 for o in orders_s if o["order_id"] in ids and o.get("activated")),
        "elapsed_s": round(elapsed, 1),
        "order_latency_s": {"median": round(statistics.median(lat), 2), "max": round(max(lat), 2)},
        "truth_failures": sc["ground_truth_failures"], "incidents": sc["incidents"],
        "precision": sc["detection"]["precision_pct"], "recall": sc["detection"]["recall_pct"],
        "rc_accuracy": sc["root_cause_accuracy_pct"],
        "recovered": f"{sc['recovered']}/{sc['recoverable']}",
        "false_auto": sc["false_auto_actions"], "false_auto_details": sc["false_auto_details"][:5],
        "misdiagnosed": sc["misdiagnosed"][:8],
        "mttd_s": sc["mttd"] and sc["mttd"]["mean_s"], "mttd_max_s": sc["mttd"] and sc["mttd"].get("max_s"),
        "mttr_s": sc["mttr"] and sc["mttr"]["mean_s"],
        "dup_charged": [o for o in ledger["duplicate_charged_orders"] if o in ids],
        "orders_with_2plus_failing_services": sum(1 for v in per_order.values() if len(v) > 1),
        "diagnosed_by": src, "yes_no_questions": len(asks),
        "in_flight_after": metrics.get("in_flight"),
        "learning": [(x["action"], x["service"], x["error_code"], x["attempts"], x["succeeded"],
                      bool(x["stopped"])) for x in fb["learning"]],
        "impact": {k: impact[k] for k in ("orders_at_risk", "orders_recovered", "value_recovered",
                                           "breaches_without_sentinel", "breaches_with_sentinel")},
    }


async def main():
    names = sys.argv[1:] or list(ROUNDS)
    out = []
    async with httpx.AsyncClient(timeout=60) as client:
        for n in names:
            print(f"▶ {n}", flush=True)
            r = await run_round(client, n, *ROUNDS[n])
            print(json.dumps(r, indent=1, ensure_ascii=False), flush=True)
            out.append(r)
    path = os.path.join(os.path.dirname(__file__), "results",
                        f"stress_{datetime.now():%Y%m%d_%H%M%S}.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf8") as fh:
        json.dump(out, fh, indent=1, ensure_ascii=False)
    print(f"  Data: {path}")


if __name__ == "__main__":
    asyncio.run(main())
