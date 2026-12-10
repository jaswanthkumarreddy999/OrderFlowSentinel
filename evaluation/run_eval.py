"""
evaluation/run_eval.py — measure OrderFlow Sentinel against ground truth.

Prerequisite: all services running (`py run.py` in another terminal).

Run:
    py -m evaluation.run_eval            # full suite
    py -m evaluation.run_eval --quick    # fewer orders per scenario
    py -m evaluation.run_eval --only payment_504_flaky inventory_429

For each scenario it: resets Sentinel, injects a fault (persistent or flaky),
sends a batch of orders, waits for Sentinel to finish resolving, then compares
Sentinel's incidents with the failures the services really produced.

Writes evaluation/results/eval_<timestamp>.json and a markdown report: latest.md for a
full run (tracked in git), partial.md for --only / --quick runs (so a partial
run never overwrites the full report).
"""

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime

import httpx

from evaluation.scoring import score, FAILURE_TYPES
from simulator.config import SERVICE_URLS, SENTINEL_URL, INJECTOR_URL

from sentinel.config import operator_key

# Resetting Sentinel between scenarios is an operator action
OPERATOR_HEADERS = {"X-Operator-Key": operator_key()}

RESULTS_DIR = os.path.join(os.path.dirname(__file__), "results")

CLEAN_ADDRESSES = [
    "12 MG Road, Mumbai 400001",
    "45 Connaught Place, Delhi 110001",
    "7 Brigade Road, Bangalore 560001",
    "21 Anna Salai, Chennai 600002",
]
# Natural (non-injected) address problems
FIXABLE_ADDRESSES = [            # right city, wrong pincode → enrich can fix
    "123 Main St, Nellore, 400001",
    "9 Temple Road, Tirupati, 110001",
    "5 Station Road, Vijayawada, 560001",
]
UNFIXABLE_ADDRESSES = [          # no usable city → must escalate
    "bad-address-no-postcode",
]

# name, injector scenario (or None), fault rate, #orders, address pool, what it shows
SCENARIOS = [
    ("baseline",               None,                   1.0, 10, CLEAN_ADDRESSES,
     "No faults — measures false alarms"),
    ("payment_504_flaky",      "payment_504",          0.5, 10, CLEAN_ADDRESSES,
     "Flaky payment gateway — retry with idempotency key"),
    ("payment_500_flaky",      "payment_500",          0.5, 10, CLEAN_ADDRESSES,
     "Flaky payment processor — retry"),
    ("inventory_503_flaky",    "inventory_503",        0.5, 10, CLEAN_ADDRESSES,
     "Inventory overloaded — retry after back-off"),
    ("inventory_429",          "inventory_429",        1.0,  6, CLEAN_ADDRESSES,
     "Inventory rate-limited — throttle + re-route to fallback"),
    ("oms_500_flaky",          "oms_500",              0.5,  8, CLEAN_ADDRESSES,
     "OMS crash — retry"),
    ("provisioning_504_flaky", "provisioning_504",     0.5,  8, CLEAN_ADDRESSES,
     "Activation gateway timeout (telecom) — retry"),
    ("provisioning_address",   "provisioning_address", 0.5,  8, CLEAN_ADDRESSES,
     "Address rejection — enrich + resubmit"),
    ("natural_bad_addresses",  None,                   1.0,  6, FIXABLE_ADDRESSES + UNFIXABLE_ADDRESSES,
     "Real wrong pincodes (fixable) + garbage address (must escalate)"),
    ("payment_credit",         "payment_credit",       1.0,  5, CLEAN_ADDRESSES,
     "Credit limit far over — Finance gets one YES/NO question"),
    ("payment_504_outage",     "payment_504",          1.0,  5, CLEAN_ADDRESSES,
     "Hard outage — retries exhausted, must escalate safely"),
    ("inventory_stockout",     "inventory_stockout",   1.0,  5, CLEAN_ADDRESSES,
     "Sold out at one warehouse — reserve the item at another"),
    ("provisioning_no_engineer", "provisioning_no_engineer", 1.0, 5, CLEAN_ADDRESSES,
     "No engineer for the install slot — rebook within 48 h"),
    ("notification_500_flaky", "notification_500",     0.5,  6, CLEAN_ADDRESSES,
     "Confirmation SMS/email failed — resend it"),
    ("oms_duplicate",          "oms_duplicate",        1.0,  4, CLEAN_ADDRESSES,
     "Duplicate order — keep the first, close the copy, tell the customer"),
    ("provisioning_no_courier", "provisioning_no_courier", 1.0, 4, CLEAN_ADDRESSES,
     "No courier on the promised date — book the next pickup, tell the customer"),
    ("provisioning_no_courier_week", "provisioning_no_courier_week", 1.0, 4, CLEAN_ADDRESSES,
     "No courier all week — refund, release stock, cancel; ask Finance above the limit"),
    ("payment_lost_response",  "payment_lost_response", 1.0, 5, CLEAN_ADDRESSES,
     "Charged but reply lost — retry must replay, not charge twice"),
    ("payment_401",            "payment_401",          1.0,  5, CLEAN_ADDRESSES,
     "Expired service token — refresh token and retry"),
    ("provisioning_delay",     "provisioning_delay",   1.0,  4, CLEAN_ADDRESSES,
     "Activation hangs mid-flight — stuck order caught by the stage watcher"),
    ("payment_delay",          "payment_delay",        1.0,  4, CLEAN_ADDRESSES,
     "Payment SLA breach — update the customer, inform ops, see it through"),
    ("oms_delay",              "oms_delay",            1.0,  4, CLEAN_ADDRESSES,
     "OMS SLA breach — update the customer, inform ops, see it through"),
]

PRODUCTS = ["PROD_001", "PROD_002", "PROD_003"]
CUSTOMERS = ["CUST_001", "CUST_002", "CUST_003"]


async def _post(client, url, **kw):
    r = await client.post(url, **kw)
    r.raise_for_status()
    return r.json()


async def _get(client, url):
    r = await client.get(url)
    r.raise_for_status()
    return r.json()


async def check_services(client) -> list:
    down = []
    targets = {"sentinel": f"{SENTINEL_URL}/health",
               "fault_injector": f"{INJECTOR_URL}/scenarios",
               **{k: f"{v}/health" for k, v in SERVICE_URLS.items()}}
    for name, url in targets.items():
        try:
            (await client.get(url, timeout=3)).raise_for_status()
        except Exception:
            down.append(name)
    return down


async def wait_until_settled(client, quiet_for: float = 4.0, timeout: float = 120.0):
    """Wait until Sentinel has finished every incident and produces no new ones.
    (Incidents still in progress, e.g. waiting on a slow LLM, must not be missed.)"""
    start, last_count, last_change = time.time(), -1, time.time()
    while time.time() - start < timeout:
        n = len((await _get(client, f"{SENTINEL_URL}/dashboard/incidents?limit=5000"))["incidents"])
        busy = (await _get(client, f"{SENTINEL_URL}/dashboard/metrics")).get("in_flight", 0)
        if n != last_count or busy:
            last_count, last_change = n, time.time()
        elif time.time() - last_change >= quiet_for:
            return
        await asyncio.sleep(0.5)


async def run_scenario(client, name, fault, rate, n, addresses, seed):
    await _post(client, f"{SENTINEL_URL}/reset", headers=OPERATOR_HEADERS)
    await _post(client, f"{INJECTOR_URL}/clear_all")
    await _post(client, f"{INJECTOR_URL}/truth/clear")
    if fault:
        await _post(client, f"{INJECTOR_URL}/inject/{fault}",
                    params={"rate": rate, "seed": seed})

    orders = [{
        "order_id": f"EVAL-{name}-{i:03d}",
        "customer_id": CUSTOMERS[i % len(CUSTOMERS)],
        "product_id": PRODUCTS[i % len(PRODUCTS)],
        "quantity": 1,
        "address": addresses[i % len(addresses)],
    } for i in range(n)]

    t0 = time.time()
    await asyncio.gather(*[
        client.post(f"{SERVICE_URLS['api_gateway']}/order", json=o, timeout=90)
        for o in orders
    ], return_exceptions=True)
    await wait_until_settled(client)
    elapsed = time.time() - t0

    await _post(client, f"{INJECTOR_URL}/clear_all")
    truth = (await _get(client, f"{INJECTOR_URL}/truth"))["entries"]
    incidents = (await _get(client, f"{SENTINEL_URL}/dashboard/incidents?limit=5000"))["incidents"]
    order_summ = (await _get(client, f"{SENTINEL_URL}/dashboard/orders"))["orders"]
    warnings = (await _get(client, f"{SENTINEL_URL}/dashboard/warnings?limit=500"))["warnings"]
    ledger = await _get(client, f"{SERVICE_URLS['payment']}/ledger")
    impact = await _get(client, f"{SENTINEL_URL}/dashboard/impact")

    ids = {o["order_id"] for o in orders}
    charged = {o: n for o, n in ledger["charges_per_order"].items() if o in ids}
    duplicate_charged = [o for o in ledger["duplicate_charged_orders"] if o in ids]
    truth = [t for t in truth if t["order_id"] in ids]
    incidents = [i for i in incidents if i["failure"]["order_id"] in ids]
    warnings = [w for w in warnings if w["order_id"] in ids]
    activated = sum(1 for o in order_summ if o["order_id"] in ids and o.get("activated"))

    return {
        "name": name, "fault": fault, "rate": rate, "orders": n,
        "orders_activated": activated, "elapsed_s": round(elapsed, 1),
        "truth": truth, "incidents": incidents, "warnings": warnings,
        "orders_charged": len(charged), "duplicate_charged": duplicate_charged,
        "score": score(truth, incidents, warnings),
        "impact": impact,
    }


def sum_impact(parts: list) -> dict:
    keys = ("orders_at_risk", "orders_recovered", "recovered_after_a_yes", "value_at_risk",
            "value_recovered", "breaches_without_sentinel", "breaches_with_sentinel",
            "breaches_avoided")
    out = {k: round(sum(p[k] for p in parts), 2) for k in keys}
    out["order_sla_s"] = parts[0]["order_sla_s"] if parts else None
    out["breach_reduction_pct"] = (round(out["breaches_avoided"] / out["orders_at_risk"] * 100, 1)
                                   if out["orders_at_risk"] else None)
    return out


def _fmt(v, suffix=""):
    return "—" if v is None else f"{v}{suffix}"


def render_markdown(overall: dict, runs: list, meta: dict) -> str:
    o = overall
    lines = [
        "# OrderFlow Sentinel — Evaluation Report",
        "",
        f"Run: {meta['started']} · seed {meta['seed']} · {meta['total_orders']} orders · "
        f"{len(runs)} scenarios · {meta['duration_s']}s",
        "",
        f"**Diagnosis engine:** {meta['diagnosis_engine']} — "
        + ", ".join(f"{n} incidents diagnosed by {'rules' if k == 'rules' else k.title()}"
                    for k, n in sorted(o['diagnosed_by'].items()))
        + (f"; the LLM agreed with the rule engine on {o['llm_rule_agreement_pct']}% of its diagnoses"
           if o.get('llm_rule_agreement_pct') is not None else "") + ".",
        "",
        "Ground truth comes from the simulated services' own failure logs, "
        "recorded independently of Sentinel's detection logic.",
        "",
        "## Headline metrics",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Detection precision | {_fmt(o['detection']['precision_pct'], '%')} |",
        f"| Detection recall | {_fmt(o['detection']['recall_pct'], '%')} |",
        f"| Root-cause accuracy (hop + action) | {_fmt(o['root_cause_accuracy_pct'], '%')} |",
        f"| Recoverable failures auto-recovered | {_fmt(o['recoverable_recovered_pct'], '%')} "
        f"({o['recovered']}/{o['recoverable']}) |",
        f"| Risky cases sent to a person for YES/NO | {_fmt(o['hard_failures_escalated_pct'], '%')} |",
        f"| False-auto-action rate | {_fmt(o['false_auto_action_rate_pct'], '%')} "
        f"({o['false_auto_actions']}/{o['auto_actions']} automated actions) |",
        f"| Orders charged more than once | {len(meta['duplicate_charged'])} "
        f"(of {meta['orders_charged']} charged, per the payment service's own ledger) |",
        f"| MTTD (mean / median) | {_fmt(o['mttd'] and o['mttd']['mean_s'], 's')} / "
        f"{_fmt(o['mttd'] and o['mttd']['median_s'], 's')} |",
        f"| SLA breaches predicted before they happened | "
        f"{_fmt(o['early_warning']['predicted_pct'], '%')} ({o['early_warning']['predicted']}/"
        f"{o['early_warning']['delays']}), mean lead time {_fmt(o['early_warning']['mean_lead_s'], 's')} |",
        f"| MTTR for auto-recovered (mean / median) | {_fmt(o['mttr'] and o['mttr']['mean_s'], 's')} / "
        f"{_fmt(o['mttr'] and o['mttr']['median_s'], 's')} |",
        f"| Orders stopped by a failure, then recovered | {meta['impact']['orders_recovered']}/"
        f"{meta['impact']['orders_at_risk']} ({meta['impact']['recovered_after_a_yes']} after a person's YES) |",
        f"| Recovered-order value | ₹{meta['impact']['value_recovered']:,.2f} of "
        f"₹{meta['impact']['value_at_risk']:,.2f} at risk |",
        f"| SLA breaches: without Sentinel → with Sentinel | {meta['impact']['breaches_without_sentinel']} → "
        f"{meta['impact']['breaches_with_sentinel']} "
        f"({_fmt(meta['impact']['breach_reduction_pct'], '%')} fewer; order SLA "
        f"{meta['impact']['order_sla_s']}s end to end) |",
        "",
        "## Detection by failure type",
        "",
        "| Type | Truth | Detected | TP | FP | FN | Precision | Recall |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for ft in FAILURE_TYPES:
        p = o["detection"]["per_type"][ft]
        lines.append(f"| {ft} | {p['truth']} | {p['detected']} | {p['tp']} | {p['fp']} | {p['fn']} | "
                     f"{_fmt(p['precision_pct'], '%')} | {_fmt(p['recall_pct'], '%')} |")
    lines += [
        "",
        "## Per scenario",
        "",
        "| Scenario | Fault (rate) | Orders | Completed | Failures | Incidents | Recall | "
        "Root cause | Auto-recovered | False auto | MTTD | MTTR |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        s = r["score"]
        lines.append(
            f"| {r['name']} | {r['fault'] or '—'} ({r['rate']}) | {r['orders']} | "
            f"{r['orders_activated']} | {s['ground_truth_failures']} | {s['incidents']} | "
            f"{_fmt(s['detection']['recall_pct'], '%')} | {_fmt(s['root_cause_accuracy_pct'], '%')} | "
            f"{s['recovered']}/{s['recoverable']} | {s['false_auto_actions']} | "
            f"{_fmt(s['mttd'] and s['mttd']['mean_s'], 's')} | "
            f"{_fmt(s['mttr'] and s['mttr']['mean_s'], 's')} |")
    if o["misdiagnosed"] or o["false_auto_details"]:
        lines += ["", "## Issues found", ""]
        for m in o["misdiagnosed"]:
            lines.append(f"- Misdiagnosed {m['order_id']} @ {m['service']} ({m['type']}): "
                         f"expected `{m['expected']}`, got `{m['got']}`")
        for f in o["false_auto_details"]:
            lines.append(f"- False auto-action on {f['order_id']}: {f['why']}")
    if meta["duplicate_charged"]:
        lines += ["", "## Duplicate charges", ""]
        lines += [f"- {oid} was charged more than once" for oid in meta["duplicate_charged"]]
    lines += [
        "",
        "## Notes",
        "",
        "- *MTTD* = failure onset → Sentinel detection. For SLA delays the onset is the moment "
        "the limit was crossed; the stage watcher catches stages that are still running, and "
        "the early-warning row shows how far ahead of the breach Sentinel warned.",
        "- *Duplicate charges* are counted from the payment service's own ledger of real "
        "charges, not from Sentinel. `payment_lost_response` charges the card and then loses "
        "the reply, so only the shared Idempotency-Key stops the retry charging again.",
        "- *Recoverable* = failures where policy allows an automated fix "
        "(retry / re-route / enrich). A persistent outage is recoverable in kind, but "
        "correctly ends in escalation once retries are exhausted.",
        "- Flaky scenarios inject the fault with the given probability per request, so "
        "retries can genuinely succeed.",
        "- *Business impact* (sentinel/impact.py): an order is at risk when a failed call or a "
        "rejection stopped it before activation (SLA delays and duplicate submissions excluded). "
        "Without Sentinel such an order waits for manual triage, so every one misses its SLA; "
        "with Sentinel only those not activated within the end-to-end SLA (the sum of the stage "
        "limits) count as breaches. Value = the order's price as placed.",
    ]
    return "\n".join(lines) + "\n"


def print_summary(overall: dict, runs: list, meta: dict):
    o = overall
    print("\n" + "=" * 72)
    print("  OVERALL")
    print("=" * 72)
    print(f"  Detection precision / recall : {_fmt(o['detection']['precision_pct'], '%')} / "
          f"{_fmt(o['detection']['recall_pct'], '%')}")
    print(f"  Root-cause accuracy          : {_fmt(o['root_cause_accuracy_pct'], '%')}")
    print(f"  Recoverable auto-recovered   : {_fmt(o['recoverable_recovered_pct'], '%')} "
          f"({o['recovered']}/{o['recoverable']})")
    print(f"  Risky cases asked YES/NO     : {_fmt(o['hard_failures_escalated_pct'], '%')}")
    print(f"  False-auto-action rate       : {_fmt(o['false_auto_action_rate_pct'], '%')} "
          f"({o['false_auto_actions']}/{o['auto_actions']})")
    print(f"  Orders charged more than once: {len(meta['duplicate_charged'])} "
          f"(of {meta['orders_charged']} charged)")
    if o["mttd"]:
        print(f"  MTTD mean / median           : {o['mttd']['mean_s']}s / {o['mttd']['median_s']}s")
    if o["mttr"]:
        print(f"  MTTR mean / median           : {o['mttr']['mean_s']}s / {o['mttr']['median_s']}s")
    im = meta["impact"]
    print(f"  Orders recovered / at risk   : {im['orders_recovered']}/{im['orders_at_risk']}, "
          f"₹{im['value_recovered']:,.2f} of ₹{im['value_at_risk']:,.2f}")
    print(f"  SLA breaches without → with  : {im['breaches_without_sentinel']} → "
          f"{im['breaches_with_sentinel']} ({_fmt(im['breach_reduction_pct'], '%')} fewer)")
    ew = o["early_warning"]
    print(f"  SLA breaches predicted early : {_fmt(ew['predicted_pct'], '%')} ({ew['predicted']}/{ew['delays']})"
          f", mean lead {_fmt(ew['mean_lead_s'], 's')}")
    print()


async def main():
    ap = argparse.ArgumentParser(description="Evaluate OrderFlow Sentinel")
    ap.add_argument("--quick", action="store_true", help="fewer orders per scenario")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--only", nargs="*", help="run only these scenario names")
    args = ap.parse_args()

    scenarios = [s for s in SCENARIOS if not args.only or s[0] in args.only]
    started = datetime.now()

    async with httpx.AsyncClient(timeout=30) as client:
        down = await check_services(client)
        if down:
            print(f"✗ Services not reachable: {', '.join(down)}")
            print("  Start everything first with:  py run.py")
            sys.exit(1)

        runs = []
        for (name, fault, rate, n, addrs, desc) in scenarios:
            if args.quick:
                n = max(3, n // 2)
            print(f"▶ {name:24s} {desc}")
            r = await run_scenario(client, name, fault, rate, n, addrs, args.seed)
            s = r["score"]
            print(f"    {r['orders']} orders, {r['orders_activated']} completed · "
                  f"{s['ground_truth_failures']} real failures · {s['incidents']} incidents · "
                  f"recall {_fmt(s['detection']['recall_pct'], '%')} · "
                  f"recovered {s['recovered']}/{s['recoverable']} · "
                  f"false-auto {s['false_auto_actions']} · {r['elapsed_s']}s")
            runs.append(r)

        await _post(client, f"{INJECTOR_URL}/clear_all")
        llm_status = await _get(client, f"{SENTINEL_URL}/llm/status")

    all_truth = [t for r in runs for t in r["truth"]]
    all_inc = [i for r in runs for i in r["incidents"]]
    all_warn = [w for r in runs for w in r["warnings"]]
    overall = score(all_truth, all_inc, all_warn)
    meta = {
        "started": started.strftime("%Y-%m-%d %H:%M:%S"),
        "seed": args.seed,
        "total_orders": sum(r["orders"] for r in runs),
        "duration_s": round((datetime.now() - started).total_seconds(), 1),
        "diagnosis_engine": (" → ".join(f"{p['label']} ({p['model']})" for p in llm_status["providers"]
                                         if p["enabled"]) + " → rules"
                             if llm_status.get("enabled") else "Rule-based knowledge base"),
        "llm": llm_status,
        "orders_charged": sum(r["orders_charged"] for r in runs),
        "duplicate_charged": [o for r in runs for o in r["duplicate_charged"]],
        "impact": sum_impact([r["impact"] for r in runs]),
    }
    print_summary(overall, runs, meta)

    os.makedirs(RESULTS_DIR, exist_ok=True)
    stamp = started.strftime("%Y%m%d_%H%M%S")
    json_path = os.path.join(RESULTS_DIR, f"eval_{stamp}.json")
    with open(json_path, "w", encoding="utf8") as fh:
        json.dump({"meta": meta, "overall": overall, "scenarios": runs}, fh, indent=2)
    full_run = not args.only and not args.quick
    md_path = os.path.join(RESULTS_DIR, "latest.md" if full_run else "partial.md")
    with open(md_path, "w", encoding="utf8") as fh:
        fh.write(render_markdown(overall, runs, meta))
    print(f"  Report : {md_path}")
    print(f"  Data   : {json_path}\n")


if __name__ == "__main__":
    asyncio.run(main())
