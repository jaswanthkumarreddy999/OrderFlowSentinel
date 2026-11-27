# OrderFlow Sentinel
### Intelligent Order-Flow Reliability and Safe Recovery
**Team Power House — Jatayu Season 6**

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
Every retry carries a unique `Idempotency-Key` header. The same key is reused across
all retry attempts for the same order+service pair. This prevents duplicate charges,
double-booking or repeated side effects even when retrying financial transactions.

### USP 04 — Feedback Loop
Every resolution outcome (success or failure) is recorded. The feedback store tracks
success rates per action type, enabling continuous improvement of the resolution engine.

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
  ├─ Root-Cause Agent      → knowledge-base → cause + evidence + confidence
  ├─ Policy Engine         → checks compliance before every action
  ├─ Resolution Engine     → retry | reroute | enrich+resubmit | escalate
  └─ Feedback Store        → records outcomes, tracks success rates
[Dashboard (3000)]
  → Live pipeline diagram, failures, root causes, resolutions, policies, market data
[Fault Injector (8010)]
  → 8 injectable fault scenarios for demo
```

---

## Tech Stack

- **Python 3.15** + **FastAPI** + **Uvicorn** — all 8 backend services
- **httpx** — async inter-service communication
- **Pydantic v2** — data models and validation
- **Pure HTML/CSS/JS** — zero-dependency dashboard
- **Python http.server** — dashboard server

---

## Running the Project

```powershell
# Single command — starts all 9 services in one terminal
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

## Stage 2 Capabilities

| Capability | What it does |
|---|---|
| **Stage watcher** | Every service reports when a stage starts. Stuck or slow stages are caught *while still running*, not only after they finally finish |
| **Predictive SLA alerts** | Normal time per stage is learned online from healthy orders (weighted mean ± 4σ). A stage running far longer than normal raises an early warning before the SLA is breached |
| **Incident clustering** | Failures sharing a signature (service, type, code, message) are grouped into one incident, with how many orders it affected, how long it lasted, its severity and whether it is still active |
| **LLM diagnosis** | Claude → Gemini → rules. See *AI Layer* below |
| **Token refresh** | On an HTTP 401 (expired token), Sentinel fetches a fresh token from the identity provider and retries |
| **Human-in-the-loop** | Escalated incidents can be approved (run the fix), resolved or rejected from the dashboard. Requires the operator key (`SENTINEL_OPERATOR_KEY`, default `operator-demo` for local demos) |
| **Persistence and audit** | Incidents and an append-only audit trail of every decision are kept in SQLite (`data/sentinel.db`), reloaded on restart. The audit trail is never cleared, and resets are audited |

---

## AI Layer — LLM Providers (optional)

Root-cause diagnosis and messy-address parsing use an LLM when one is configured,
trying providers in order and falling back to the rule engine if none can answer:

```
Claude (Anthropic)  →  Gemini (Google AI Studio)  →  rule-based knowledge base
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

The dashboard header shows which engine is diagnosing (`Diagnosis: Gemini · …`).
LLMs only *recommend* — the policy engine still decides what runs automatically.
Answers are schema-validated, low-confidence ones are escalated, and a rate-limited
provider is skipped until its quota resets. Options (models, effort, order, `SENTINEL_LLM=off`)
are documented at the top of `sentinel/llm.py`.

---

## Measuring It — Evaluation Harness

With the services running (`py run.py`), in a second terminal:

```powershell
py -m evaluation.run_eval          # full suite: 13 scenarios, ~90 orders, ~3 min
py -m evaluation.run_eval --quick  # half the orders
```

Each scenario resets Sentinel, injects a fault — **persistent** (outage) or
**flaky** (fires with a given probability, so retries can genuinely succeed) —
sends a batch of orders, then scores Sentinel against **ground truth**: every
simulated service logs the failures it really produced, independently of
Sentinel's detection logic (`simulator/services/common.py`).

It reports the use-case success metrics: detection precision/recall per failure
type, root-cause accuracy, MTTD, MTTR, % auto-recovered, and the
false-auto-action rate. Results go to `evaluation/results/latest.md` (+ JSON).

---

## Target Segments

- **Retail & e-commerce** — payments, stock and fulfilment
- **Telecom** — service activation and provisioning
- **Logistics** — shipment booking and tracking
- **Enterprise workflows** — connected APIs and microservices

---

## Current Limitations & Honest Assessment

### The Address Enrichment Problem

The current address enrichment logic (Stage 1 POC) uses:
1. A rule-based parser that splits by commas to find the city name
2. India Post API to look up the correct pincode for that city
3. A scoring engine to pick the best matching post office

**This works well for clean, comma-separated addresses** like
`123 Main St, Nellore, 400001` and handles common cases like:
- Wrong pincodes (`Nellore 400001` → `524001`)
- Spelling variants (`tirupathi` → `tirupati` → `517501`)
- Renamed cities (`Kadapa` → Cuddapah district → `516001`)
- Sub-cities as blocks (`Rayachoti` → Cuddapah district, Block: Rayachoti → `516269`)

**But it breaks on messy real-world input** like:
- Missing commas — `123 Main St rayachoty Kadapa 400001` → parser reads
  `"rayachoty Kadapa"` as one token, API finds nothing
- Multi-word city names without delimiters
- Addresses in regional scripts or transliterations

Every new failure pattern requires a new rule. India has 640+ districts,
7,000+ sub-districts and 100,000+ pincodes across 22 official languages.
No finite ruleset can cover all of them.

---

## Stage Roadmap — From POC to AI Brain

### Stage 1 — Rule-Based POC (Current ✅)

What we built:
- Rule-based failure detector, knowledge-base root-cause agent
- India Post API for dynamic pincode lookup
- Scoring engine to pick the best-matching post office
- Policy engine, idempotency keys, feedback loop
- Live dashboard with 10 tabs

**Limitation:** The enrichment engine thinks in rules, not meaning.
It cannot understand intent the way a human postal clerk does.

---

### Stage 2 — Hybrid LLM + API Verification (Next)

**The insight:** A human reading `123 Main St, rayachoty Kadapa 400001`
immediately understands:
- `rayachoty` = Rayachoti (a town, minor spelling variant)
- `Kadapa` = the district
- `400001` = wrong (that's Mumbai's pincode)

They don't need commas. They understand **intent, context and geography**.

**The approach:**

```
Raw address (any format, any spelling)
       ↓
Step 1 — LLM Parse & Structure
  Prompt: "You are an Indian postal address expert.
           Parse this address and identify: street, town,
           district, state, pincode. Fix spelling errors.
           Return structured JSON."
  → { street, town, district, state, existing_pincode }
       ↓
Step 2 — India Post API Verification
  Use the LLM-extracted city name to call India Post API
  → confirmed correct pincode (authoritative ground truth)
       ↓
Step 3 — Confidence Score
  High confidence (LLM + API agree) → auto-fix and resubmit
  Low confidence (LLM uncertain)    → show reasoning to operator
                                      suggest correction, don't guess
```

**Why LLM + API is better than LLM alone:**
- LLMs can hallucinate pincodes — they might confidently produce `516270`
  instead of `516269`
- India Post API is the authoritative source — 100% accurate for real pincodes
- Together: LLM handles the messy human input, API provides ground truth

**Recommended models:**
- `GPT-4o mini` — cheap (~$0.00015/call), fast (1-2s), excellent at
  structured Indian address parsing
- `Gemini 1.5 Flash` — free tier available, good at Indian geography
- `ai4bharat/indic-bert` — open-source, trained on Indian text, can run locally

---

### Stage 3 — Full AI Agent (Production Vision)

The ultimate version of OrderFlow Sentinel thinks like a senior
operations engineer, not a rulebook:

```
Failure detected
       ↓
LLM Agent receives:
  - Full order context (customer, product, address, history)
  - Failure details (service, error code, error message)
  - Past resolution outcomes for similar failures (from feedback store)
  - Business rules and constraints
       ↓
Agent reasons:
  "This is a payment gateway timeout. The last 3 times
   this happened at 2pm on weekdays, retrying after 2s
   succeeded 90% of the time. Customer has a delivery
   slot in 4 hours. I should retry now."
       ↓
Agent acts:
  - Auto-resolves with explanation
  - If uncertain: writes a human-readable diagnosis with
    recommended action and confidence score
  - Learns from every outcome
```

**Key additions over Stage 2:**
- LLM reads historical patterns from the feedback store
- Agent considers business context (delivery slots, customer tier,
  order value) when choosing actions
- Natural language explanations visible to operators in the dashboard
- Reinforcement learning loop — agent improves from every resolved failure

**Technologies:**
- LangChain / LlamaIndex for agent orchestration
- OpenAI Function Calling or Tool Use for structured actions
- Vector database (Chroma / Pinecone) for semantic search over
  past failure patterns
- Fine-tuned embedding model for failure classification

---

## The Core Principle

> **A rule-based system asks: "Does this match a known pattern?"**
>
> **An AI brain asks: "What is this person trying to do,
> and what is the safest way to help them succeed?"**

The first is a lookup table. The second is understanding.
OrderFlow Sentinel's roadmap is the journey from one to the other.

The POC demonstrates the concept and the value clearly.
The LLM layer makes it production-ready for the real world.

---

## Team

**Team Power House — Jatayu S6**

1. T. Jaswanth Kumar Reddy
2. Sk. Sana Saniya Banu
3. A. Lakshmi Sindhura
4. A. Rajeshwari

*"Order reliability and safe recovery for connected services."*
