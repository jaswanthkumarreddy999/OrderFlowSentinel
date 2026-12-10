# OrderFlow Sentinel
### Intelligent Order-Flow Reliability and Safe Recovery
**Team Power House — Jatayu Season 6**

[![CI](https://github.com/jaswanthkumarreddy999/OrderFlowSentinel/actions/workflows/ci.yml/badge.svg)](https://github.com/jaswanthkumarreddy999/OrderFlowSentinel/actions/workflows/ci.yml)

| Stage 2 deliverable | Where |
|---|---|
| Architecture document | [docs/OrderFlow_Sentinel_Architecture_Document.docx](docs/OrderFlow_Sentinel_Architecture_Document.docx) |
| Pitch deck (5 slides, 20 min) | [docs/OrderFlow_Sentinel_Pitch.pptx](docs/OrderFlow_Sentinel_Pitch.pptx) |
| Scenario guide (all 21, who gets what message) | [SCENARIOS.md](SCENARIOS.md) |
| Working POC | `py run.py`, then http://localhost:3000 → *Scenarios* tab ([Running the Project](#running-the-project)) |
| Documented code | [Project Structure](#project-structure); every module starts with a header comment; API reference at http://localhost:9000/docs while running |
| Measured results | [evaluation/results/latest.md](evaluation/results/latest.md) |

---

## Market Opportunity

The **Global Order Management Market** is projected to reach **$199.1 billion by 2030**,
growing at a CAGR of **~16.6%** from 2024, driven by the rapid rise of e-commerce and
digital services. This highlights the urgent need for intelligent, automated solutions
like OrderFlow Sentinel.

| Year | Market Size |
|------|------------|
| 2024 | $72.4B     |
| 2025 | $89.7B     |
| 2026 | $101.2B    |
| 2027 | $119.8B    |
| 2028 | $142.1B    |
| 2029 | $168.3B    |
| 2030 | $199.1B    |

*Source: Jatayu Season 6 Use Case Document*

---

## Problem Statement

As online orders grow through multiple channels — commerce, marketplaces and wholesale
distribution — inventory reservation, dispatch and customer notification become
increasingly complex. A lack of visibility leads to stockouts, delayed fulfilments and
inaccurate order tracking, impacting both businesses and customers.

**Three failure types cause 90% of order breakdowns:**
- **API Response Errors** — 4xx/5xx, timeouts, auth failures, rate limits
- **Order Delays** — orders stuck beyond SLA between pipeline stages
- **Order Rejections** — validation, payment, inventory or address failures

---

## Solution

OrderFlow Sentinel is an AI layer that sits across the order pipeline and:

| Step | What it does |
|------|-------------|
| **Detect**   | Watches all API telemetry + order events in real time |
| **Diagnose** | Pinpoints the exact failing hop with root-cause explanation + confidence score |
| **Decide**   | Checks policy before acting — auto or human required |
| **Recover**  | Retries / reroutes / enriches — with idempotency keys to prevent duplicates |
| **Verify**   | Records every outcome in the feedback store |
| **Escalate** | Sends unresolvable failures to the operator with pre-filled diagnosis |

---

## Unique Selling Propositions

### USP 01 — Explainable Diagnosis
Every failure comes with an AI-generated explanation: which service failed, why it
failed, what the evidence is, and what confidence level (75–95%) the agent has.
Operators see reasoning, not just alerts.

### USP 02 — Policy-Controlled Recovery
Every automated action is governed by an explicit policy definition:
- **Reversible, low-risk actions** (retry with idempotency, reroute) → auto-allowed
- **Financial decisions** (credit override, refund) → human approval required
- **Data modifications** (address normalisation) → auto-allowed for safe transformations only

This ensures data privacy and compliance at every step.

### USP 03 — Idempotency-Safe Retries
Every call to the payment service carries an `Idempotency-Key` derived from the order
(`idem-<order_id>-<service>`), so the pipeline's first call and every recovery retry
(direct retry, token refresh, or re-running the upstream chain) send the **same** key.
The payment service records each real charge in a ledger and, when a key repeats,
replays the earlier result instead of charging again.

This is tested, not just claimed: the `payment_lost_response` fault charges the card and
then loses the reply (HTTP 504). Sentinel can't tell that from a failed charge, so it
retries; the shared key turns that retry into a replay. The evaluation counts orders
charged more than once straight from the payment ledger (`GET :8004/ledger`).

### USP 04 — Feedback Loop
Every resolution outcome (success or failure) is recorded, and Sentinel **learns** from it.
For fixes that only work when the other service is healthy (retry, reroute, token refresh) it
tracks every try per error (service + failure type + error code). When the same fix fails
**three times in a row** for the same error, Sentinel stops running it automatically: the next
orders go straight to one YES/NO question instead of each waiting on retries, and the
operations lead is told once. It trusts the fix again as soon as a person-approved try works,
or after 30 minutes. A fix that failed because of one bad order (an address, a credit limit)
is not learned from. The **Feedback Loop** tab shows what Sentinel has learned
(`GET /dashboard/feedback` → `learning`).

### Business impact
The use case measures success in **recovered-order value** and **SLA-breach reduction**. The
Overview tab shows both live (`GET /dashboard/impact`), and the evaluation reports them: an
order is *at risk* when a failed call or a rejection stopped it before activation; without
Sentinel it waits for manual triage and misses its end-to-end SLA (the sum of the stage
limits, 34 s). Latest run: **62 of 83** stopped orders recovered, **₹20,249** of ₹26,999,
and SLA breaches **83 → 21** (74.7% fewer). See `sentinel/impact.py`.

### Operator access
Every operator action (answering YES/NO, approve / resolve / reject, reset, delete) needs the
`X-Operator-Key` header. Set `SENTINEL_OPERATOR_KEY`, or Sentinel generates a key on first
start in `data/operator_key` (never committed); `run.py` prints it and the dashboard asks for
it once per browser. Only the dashboard may call Sentinel from a browser (CORS); add a hosted
dashboard with `SENTINEL_ALLOWED_ORIGINS`.

---

## Architecture

```
[Simulated Order Pipeline]
  API Gateway (8001)
       ↓
  OMS Service (8002)
       ↓
  Inventory Service (8003)
       ↓
  Payment Service (8004)
       ↓
  Provisioning Service (8005)
       ↓
  Notification Service (8006)
       ↓ (telemetry events after every step)
[OrderFlow Sentinel Core (9000)]
  ├─ Telemetry Collector   → stores all events keyed by order_id
  ├─ Failure Detector      → classifies: api_error | delay | rejection
  ├─ Stage Watcher         → stuck / slow stages caught while still running
  ├─ Root-Cause Agent      → Claude → Gemini → saved answer → rules → cause + evidence + confidence
  ├─ Policy Engine         → checks compliance before every action
  ├─ Resolution Engine     → retry | reroute | token refresh | enrich+resubmit |
  │                           other warehouse | reschedule | escalate
  ├─ Feedback Store        → records outcomes, tracks success rates
  └─ Storage               → incidents + append-only audit trail (SQLite)
[Dashboard (3000)]
  → Live pipeline diagram, failures, root causes, resolutions, policies, market data
[Fault Injector (8010)]
  → 20 injectable faults, 21 scenarios for demo (20 planned + 1 unplanned error)
```

---

## Tech Stack

- **Python 3.11+** + **FastAPI** + **Uvicorn** — Sentinel and the 8 simulated services (developed on 3.15, CI on 3.13)
- **httpx** — async inter-service communication
- **Pydantic v2** — data models and validation
- **Pure HTML/CSS/JS** — zero-dependency dashboard
- **Python http.server** — dashboard server

---

## Running the Project

```powershell
# One-time setup: installs the dependencies from pyproject.toml (+ pytest and ruff)
py -m pip install -e ".[dev]"

# Single command — starts Sentinel, the simulated pipeline, the fault injector and the dashboard
py run.py

# Open dashboard
# Navigate to http://localhost:3000

# Stop everything
Ctrl+C
```

### Run with Docker

```powershell
docker compose up --build
```

The whole stack runs in one container; open http://localhost:3000. Incidents and the audit
trail persist in `./data`. LLM keys are passed through from your environment, never baked
into the image.

---

## Autonomy: act, then inform

| Level | What Sentinel does | Examples |
|---|---|---|
| 🟢 Fix it | Acts and logs it | Retries, reroute, token refresh, address fix |
| 🔵 Fix it, then inform | Acts first, then tells the owner (Finance, Warehouse, Field ops, Order desk, Ops lead, On-call) | Other warehouse, rebooked install, duplicate closed, slow stage seen through, refund ≤ limit, credit ≤ 10% over |
| 🔴 Ask first | One clear YES/NO question with a recommendation and a safe default on timeout | Refund above the limit, credit far over the limit, a fix that did not work |

Risk appetite is configurable: `SENTINEL_CREDIT_AUTO_OVERAGE` (default 0.10),
`SENTINEL_REFUND_AUTO_LIMIT` (500), `SENTINEL_DUPLICATE_WINDOW_S` (600),
`SENTINEL_OUTAGE_ORDERS` (5, pages on-call), `SENTINEL_APPROVAL_TIMEOUT_S` (900).
Code: `sentinel/resolution/autonomy.py`, `sentinel/notify.py`, `sentinel/resolution/actions/`.

---

## Stage 2 Capabilities

| Capability | What it does |
|---|---|
| **Stage watcher** | Every service reports when a stage starts. Stuck or slow stages are caught *while still running*, not only after they finally finish |
| **Predictive SLA alerts** | Normal time per stage is learned online from healthy orders (weighted mean ± 4σ). A stage running far longer than normal raises an early warning before the SLA is breached |
| **Incident clustering** | Failures sharing a signature (service, type, code, message) are grouped into one incident, with how many orders it affected, how long it lasted, its severity and whether it is still active |
| **LLM diagnosis** | Claude → Gemini → rules. See *AI Layer* below |
| **Token refresh** | On an HTTP 401 (expired token), Sentinel fetches a fresh token from the identity provider and retries |
| **Acts like a human operator** | Three levels of autonomy, decided by risk: **fix it** (routine), **fix it, then inform** the owner (stock, appointments, small refunds or credit overages), or **ask first** (very risky: large refunds, big credit overrides, low AI confidence). Former "needs a person" cases now have a playbook: credit review, close duplicate, expedite a slow stage, rebook a late delivery (refund only if nothing can deliver it that week) |
| **Clear YES/NO questions** | When a person is needed, Sentinel sends one message: what happened, its recommendation, "Reply YES to …", "Reply NO to …", and the safe default it applies if nobody answers by the deadline. Answered from the dashboard's **Inbox** tab or `POST /notifications/{id}/answer`, always with the operator key. **One problem, one question:** while a question is waiting, more orders with the same kind of problem join it instead of asking again: the same error at the same service ("40 orders on hold at payment"), rejected addresses, credit overages, refunds or duplicates. The question lists every order with its own detail (amount, reason) and, for money, the total ("Approve credit overages for 12 orders ($3,749.88 in all)?"); one answer applies to all of them |
| **Customers kept informed** | The customer gets a plain message whenever something changes (pincode corrected, installation slot moved, delivery rebooked, refunded, delayed, duplicate closed), ending with what, if anything, they need to do. Usually: nothing |
| **Scenario walkthroughs** | A *Scenarios* tab with 21 real-world order problems, one for every injectable fault, including one error nobody planned for (it goes to a person as a YES/NO question) (wrong pincode, item sold out, no engineer for the install slot, payment timeout, charged-but-no-confirmation, flash-sale overload, missing confirmation SMS, credit limit, duplicate order, stuck activation, expired service login and more). Each can be sorted and filtered, explains what the customer sees, why it happens, what happens without Sentinel and what happens with it, and runs live: a real order goes through the pipeline and every step (detect, diagnose, policy, action, outcome) appears as it happens |
| **Stock re-sourcing and rescheduling** | Out of stock at one warehouse → Sentinel reserves the item at another (before payment, so nothing is charged twice). No engineer for the booked slot → it rebooks the earliest slot within 48 hours and tells the customer. Anything outside those bounds goes to a person |
| **Charge-once payments** | The payment service keeps a ledger and honours `Idempotency-Key`, so a retry after a lost response replays the charge instead of repeating it. The evaluation reports duplicate charges from that ledger |
| **Persistence and audit** | Incidents and an append-only audit trail of every decision are kept in SQLite (`data/sentinel.db`), reloaded on restart. The audit trail is never cleared, and resets are audited |

---

## AI Layer — LLM Providers (optional)

Root-cause diagnosis and messy-address parsing use an LLM when one is configured,
trying providers in order. If none can answer, a saved answer for the same failure is
replayed; with none saved, the rule engine answers:

```
Claude (Anthropic)  →  Gemini (Google AI Studio)  →  saved LLM answer  →  rule-based knowledge base
```

Save a key once as a Windows user variable (never in code or chat), then start as usual:

```powershell
setx GEMINI_API_KEY "your-key"        # free tier: Google AI Studio
setx ANTHROPIC_API_KEY "your-key"     # optional: Claude, tried first
py run.py
```

**Changing or adding keys.** Run `setx` again with a new key at any time; Sentinel re-reads
keys on every request, so no restart is needed. To add capacity, list several keys:
`setx GEMINI_API_KEYS "key1,key2,key3"`. Each is tried in turn when one hits its quota.
Gemini quotas are **per Google Cloud project, not per key**, so extra keys only help if they
come from different projects (e.g. one per teammate's Google account).

**Before a demo**, check every key and see when the free quota resets:

```powershell
py -m sentinel.llm_check
```

Free-tier daily quotas reset at midnight Pacific (1:30 PM IST); live usage is at
https://aistudio.google.com/rate-limit. Avoid running the full evaluation (≈65 LLM calls)
shortly before presenting.

**If the quota runs out mid-demo**, the scenarios still show the LLM's diagnosis: every LLM
answer is saved to `data/llm_memory.json`, and when no provider can answer, the saved answer
for the same failure is replayed (marked `Gemini · saved` on the dashboard) before falling
back to the rule engine. All 21 scenarios are already saved; run each scenario once with a
working key to refresh them. See what is saved with `py -m sentinel.llm_memory`.

The dashboard header shows which engine is diagnosing (`Diagnosis: Gemini · …`).
LLMs only *recommend* — the policy engine still decides what runs automatically.
Answers are schema-validated, low-confidence ones are escalated, and a rate-limited
provider is skipped until its quota resets. Options (models, effort, order, `SENTINEL_LLM=off`)
are documented at the top of `sentinel/llm.py`.

---

## Measuring It — Evaluation Harness

With the services running (`py run.py`), in a second terminal:

```powershell
py -m evaluation.run_eval          # full suite: 22 scenarios, ~136 orders, ~4 min
py -m evaluation.run_eval --quick  # half the orders
py -m evaluation.stress_test       # several faults at once, up to 150 orders at once
```

**Stress test** (`evaluation/stress_test.py`): four rounds with a fault on 3–5 services at
the same time, 40–150 concurrent orders, scored the same way. Latest run (10 Dec 2026):
every round 100% detection precision and recall, 100% correct diagnosis, 0 unsafe automatic
actions, 0 double charges, no errors or stuck incidents; detection stays under 1 s at 150
concurrent orders (mean 0.40 s); when Gemini hits its rate limit under load, the rule engine
diagnoses instead, still correctly. A total payment outage with 40 orders produces **one**
YES/NO question for the on-call engineer, and one YES sends all 40 through.

**Stress Test tab** (dashboard → *Test* → *Stress Test*): the same idea, live and adjustable,
for demos. Choose how many orders (up to 2,000) and how many go at once (up to 1,000), then either pick the
faults and their failure rates or let every wave draw 1–5 random faults; optionally a share of
orders with a wrong pincode, and a seed to repeat a run exactly. Presets: *Learning demo*,
*Payment outage*, *Everything flaky*, *Load burst*, *1,000 at once*, *Peak day* (2,000 orders).
"Sentinel starts from zero" clears what it
has learned first. After each wave the page scores Sentinel against the services' own failure
logs and charts, wave by wave, whether it is getting better as orders grow: time to diagnose
(a failure already diagnosed reuses that answer, and orders failing together share one AI
call), AI calls against answers reused, time to handle a failure, fixes it learned to stop, and
stage timings learned for early warnings. Learning demo, 10 Dec 2026: 100 orders in 10 random
waves, 63 of 63 failures caught and correctly diagnosed, 0 unsafe actions, 0 double charges,
11 AI calls for 63 failures (83% of diagnoses reused), average diagnosis 1,057 ms after wave 1
and 528 ms after wave 10.

**At scale** (10 Dec 2026, one laptop, every service a single Python process):

| Run | Orders completed | Failures caught | Precision | Diagnosis right | Unsafe / double charges | Time to detect (mean) |
|---|---|---|---|---|---|---|
| 1,000 orders at once, 3 random faults | 989 | 932 of 932 | 100% | 100% | 0 / 0 | 1.2 s |
| 2,000 orders, 4 waves of 500, new random faults each wave | 1,960 | 1,060 of 1,060 | 100% | 100% | 0 / 0 | 0.33 s |

Seven AI calls diagnosed all 932 failures of the 1,000-order burst; the rest reused an answer.
Orders not completed are on hold behind a question to a person (one question for all of them).
Getting there took five changes, all of which a real deployment needs too:

- **Telemetry is shipped in batches, in the background.** Services queue events and one
  worker per service sends what has queued up in a single request (`POST /telemetry/events`);
  an order never waits for its monitor. One request per event could not keep up with
  ~15,000 events and lost failures.
- **Sentinel answers an event at once** and handles the failure in the background, so a slow
  diagnosis or a retry never holds up the service that reported it.
- **Trace context on every hand-off.** Each service tells the next which stage called it and
  when that stage started; Sentinel measures the hand-off exactly from that, even when events
  arrive out of order. The services' ground truth records a hand-off that took longer than
  the previous stage's limit, so overload slowness is scored as real.
- **Lag-aware stage watching.** When telemetry is arriving late, Sentinel waits out the lag
  before calling a running stage stuck (the breach time itself is not moved); with telemetry
  on time it calls a breach the moment it happens, as before.
- **Shared keep-alive connections** between services, so a burst does not run Windows out
  of local ports.

**What it is worth.** The Stress Test tab turns each run's real results into money, with
the assumptions on the page to edit (defaults, the same as the pitch deck's: 10% of stalled
orders abandoned, 25% gross margin, ₹100 to handle a failure by hand (20 minutes at ₹300 an
hour), ₹0.10 per AI call): order value kept moving,
revenue and profit protected, support cost avoided, AI cost, and the total added to profit,
with a running total per wave. It projects a month from the value per failure handled and a
realistic failure rate (default 2% of orders), not from the test's own, much higher, failure
rate. From the 1,000-order burst: ₹2.06 L of orders kept moving and ₹98,259 added to profit
(mostly support cost avoided) for under ₹1 of AI; at 1 lakh orders a month with 2% failing,
about ₹2.1 L a month, ₹25 L a year. A projection from test data, not a measurement.

Each scenario resets Sentinel, injects a fault — **persistent** (outage) or
**flaky** (fires with a given probability, so retries can genuinely succeed) —
sends a batch of orders, then scores Sentinel against **ground truth**: every
simulated service logs the failures it really produced, independently of
Sentinel's detection logic (`simulator/services/common.py`).

It reports the use-case success metrics: detection precision/recall per failure
type, root-cause accuracy, MTTD, MTTR, % auto-recovered, the
false-auto-action rate, early SLA warnings, and orders charged more than once.
Results go to `evaluation/results/latest.md` (+ JSON).

All scenarios are faults we inject ourselves, one at a time, so the scores describe
these scenarios, not production traffic.

### Unit tests and lint

```powershell
py -m pytest -q
py -m ruff check .
```

GitHub Actions runs both on every push (`.github/workflows/ci.yml`). A full evaluation run
writes `evaluation/results/latest.md`, which is kept in git; `--only` and `--quick` runs write
`partial.md` instead, so they never replace the full report.

---

## Project Structure

```
OrderFlowSentinel/
├── pyproject.toml            dependencies and tool settings (pytest, ruff)
├── run.py                    one-command launcher for the whole stack
├── Dockerfile, docker-compose.yml
├── sentinel/                 THE PRODUCT — never imports simulator/ or evaluation/
│   ├── config.py             service URLs, SLAs, operator key (env-overridable: OFS_URL_<SERVICE>)
│   ├── api/                  FastAPI app + routes: telemetry (single and batched), dashboard, operator
│   ├── pipeline.py           detect → diagnose → policy → recover → record, stage-watcher loop
│   ├── incidents.py          finishing an incident once a person answers YES/NO
│   ├── impact.py             orders and money at risk, per incident
│   ├── http_pool.py          shared keep-alive connections for Sentinel's own calls
│   ├── state.py              in-memory views (rebuilt from SQLite on start-up)
│   ├── telemetry/            event models, per-order timelines
│   ├── detection/            failure detector, stage watcher (learned baselines)
│   ├── analysis/             LLM root-cause agent, rule knowledge base, clustering
│   ├── resolution/           policy engine, resolution engine, autonomy (risk limits),
│   │                         address reading, actions/ (one file per action)
│   ├── feedback/             outcome statistics
│   ├── llm.py, llm_check.py  provider chain (Claude → Gemini → rules), pre-demo key check
│   ├── llm_memory.py         saved LLM answers, replayed when no provider can answer
│   ├── notify.py             notification centre: inform roles, message customers, YES/NO approvals
│   └── storage.py            SQLite incidents + append-only audit trail
├── simulator/                DEMO / TEST ENVIRONMENT — the simulated order pipeline
│   ├── services/             gateway, OMS, inventory (×2), payment, provisioning, notification
│   ├── fault_injector.py     20 named faults (port 8010)
│   ├── demo_api.py           live scenario walkthroughs, served by the fault injector
│   ├── stress_api.py         the Stress Test tab's runner (waves of orders, scored per wave)
│   ├── scenarios.py          the 21 scenarios, ranked by frequency and value
│   └── order_producer.py     optional background traffic: py -m simulator.order_producer
├── dashboard/                static operator UI (no build step)
├── evaluation/               run_eval.py (scenarios), stress_test.py (multi-fault), scoring.py
├── tests/                    141 unit tests, including an architecture guard
├── data/                     llm_memory.json (saved LLM answers, in git); sentinel.db (local only)
├── .github/workflows/ci.yml  lint and tests on every push
└── docs/                     architecture document (.docx, .pdf), pitch deck
    ├── architecture/         document source, diagram generator, screenshots
    └── pitch/                deck generator
```

Sentinel talks to the pipeline only over HTTP: services send telemetry to `POST /telemetry/events` (batched; `/telemetry/event` takes one),
and recovery calls the services' own endpoints. Pointing it at a real pipeline means setting the
`OFS_URL_<SERVICE>` variables — nothing in `simulator/` is needed.

---

## Target Segments

- **Retail & e-commerce** — payments, stock and fulfilment
- **Telecom** — service activation and provisioning
- **Logistics** — shipment booking and tracking
- **Enterprise workflows** — connected APIs and microservices

---

## Address Enrichment — From Rules to Understanding

Stage 1 parsed addresses with rules: split on commas to find the city, look the city up
in the India Post API, and score the post offices to pick a pincode. That works for clean
input like `123 Main St, Nellore, 400001`, including wrong pincodes, spelling variants
(`tirupathi` → `517501`), renamed cities (`Kadapa` → Cuddapah) and sub-cities
(`Rayachoti` → `516269`).

It broke on messy real-world input: missing commas (`123 Main St rayachoty Kadapa 400001`),
multi-word city names without delimiters, and transliterations. India has 640+ districts,
7,000+ sub-districts and 100,000+ pincodes across 22 official languages, so no finite
ruleset covers it.

**Stage 2 (built)** reads the address the way a postal clerk would
(`sentinel/resolution/address_llm.py`):

```
Raw address (any format, any spelling)
       ↓
Step 1 — LLM parse (Claude → Gemini)
  → { street, locality, town, district, state, pincode_in_text, confidence }
  The model copies any pincode as written; it never supplies the final one.
       ↓
Step 2 — India Post API verification
  → the authoritative pincode for the parsed town / district
       ↓
Step 3 — Decide
  Confidence ≥ 60% and India Post returns a pincode → fix and resubmit once
  Low confidence, not an address, no pincode found,
  or still rejected after the resubmit             → escalate with the reasoning shown
```

LLM for meaning, India Post for the facts: a model can confidently produce `516270`
instead of `516269`, so the pincode always comes from the API. With no LLM key configured,
enrichment falls back to the Stage 1 rule parser.

---

## Stage Roadmap — From POC to AI Brain

### Stage 1 — Rule-Based POC ✅

- Rule-based failure detector, knowledge-base root-cause agent
- India Post API for dynamic pincode lookup, scoring engine for post offices
- Policy engine, idempotency keys, feedback loop
- Live dashboard

### Stage 2 — Hybrid LLM + Verification ✅ (current)

- LLM root-cause diagnosis (Claude → Gemini → rules), schema-validated, policy still decides
- LLM address parsing verified against India Post
- Stage watcher, predictive SLA alerts, incident clustering
- Token refresh, operator approve / resolve / reject, SQLite audit trail
- Charge-once payments: shared idempotency keys and a payment ledger
- Evaluation harness scored against ground truth from the services themselves

---

### Stage 3 — Industrialisation (plan)

The principle does not change in Stage 3: **the AI recommends, the policy engine decides**.
A fully autonomous agent was considered and rejected (architecture document, section 7),
because it gives no hard guarantee against a harmful action on money or stock.

1. **Learn more from outcomes.** Done in Stage 2: a fix that keeps failing for one error stops
   running automatically. Next: choose among fixes by their past success per error, and find
   similar past incidents (embeddings) to explain new ones.
2. **Harder tests.** Overlapping faults, noisy traffic and public microservice trace datasets,
   not one injected fault at a time.
3. **Production plumbing.** An event broker between services and Sentinel, PostgreSQL in
   place of SQLite, more than one node.
4. **Enterprise access.** SSO with operator roles (the key and CORS allow-list are done).
5. **Real integrations.** An actual OMS, courier and payment APIs, through the same
   telemetry contract and the services' own endpoints.
6. **Resilience.** Circuit breakers with queued replay after an outage, ledgers for every
   side-effecting service (not only payment), a local pincode directory cache.

Similar past incidents could be found with embeddings and a vector store (e.g. Chroma)
for the learning loop; that is an option for item 1, not a commitment.

---

## The Core Principle

> **A rule-based system asks: "Does this match a known pattern?"**
>
> **An AI brain asks: "What is this person trying to do,
> and what is the safest way to help them succeed?"**

Sentinel uses both. The LLM brings understanding: it reads the order's timeline and messy
input such as addresses. The rules and the policy engine bring guarantees: they decide what
may run without a person, and they keep working when no LLM is available.
**The AI recommends; the policy decides.**

---

## Team

**Team Power House — Jatayu S6**

1. T. Jaswanth Kumar Reddy
2. Sk. Sana Saniya Banu
3. A. Lakshmi Sindhura
4. A. Rajeshwari

*"Order reliability and safe recovery for connected services."*
