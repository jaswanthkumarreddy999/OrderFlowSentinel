# OrderFlow Sentinel — Evaluation Report

Run: 2026-12-07 11:40:08 · seed 42 · 136 orders · 22 scenarios · 213.0s

**Diagnosis engine:** Gemini (gemini-3.5-flash-lite) → rules — 97 incidents diagnosed by Gemini; the LLM agreed with the rule engine on 100.0% of its diagnoses.

Ground truth comes from the simulated services' own failure logs, recorded independently of Sentinel's detection logic.

## Headline metrics

| Metric | Value |
|---|---|
| Detection precision | 100.0% |
| Detection recall | 100.0% |
| Root-cause accuracy (hop + action) | 100.0% |
| Recoverable failures auto-recovered | 81.8% (72/88) |
| Risky cases sent to a person for YES/NO | 100.0% |
| False-auto-action rate | 0.0% (0/72 automated actions) |
| Orders charged more than once | 0 (of 118 charged, per the payment service's own ledger) |
| MTTD (mean / median) | 0.063s / 0.057s |
| SLA breaches predicted before they happened | 100.0% (12/12), mean lead time 5.73s |
| MTTR for auto-recovered (mean / median) | 3.322s / 2.308s |

## Detection by failure type

| Type | Truth | Detected | TP | FP | FN | Precision | Recall |
|---|---|---|---|---|---|---|---|
| api_error | 50 | 50 | 50 | 0 | 0 | 100.0% | 100.0% |
| rejection | 35 | 35 | 35 | 0 | 0 | 100.0% | 100.0% |
| delay | 12 | 12 | 12 | 0 | 0 | 100.0% | 100.0% |

## Per scenario

| Scenario | Fault (rate) | Orders | Completed | Failures | Incidents | Recall | Root cause | Auto-recovered | False auto | MTTD | MTTR |
|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | — (1.0) | 10 | 10 | 0 | 0 | — | — | 0/0 | 0 | — | — |
| payment_504_flaky | payment_504 (0.5) | 10 | 9 | 6 | 6 | 100.0% | 100.0% | 5/6 | 0 | 0.069s | 6.417s |
| payment_500_flaky | payment_500 (0.5) | 10 | 9 | 6 | 6 | 100.0% | 100.0% | 5/6 | 0 | 0.068s | 2.544s |
| inventory_503_flaky | inventory_503 (0.5) | 10 | 9 | 6 | 6 | 100.0% | 100.0% | 5/6 | 0 | 0.075s | 2.496s |
| inventory_429 | inventory_429 (1.0) | 6 | 6 | 6 | 6 | 100.0% | 100.0% | 6/6 | 0 | 0.044s | 2.269s |
| oms_500_flaky | oms_500 (0.5) | 8 | 7 | 4 | 4 | 100.0% | 100.0% | 3/4 | 0 | 0.068s | 2.341s |
| provisioning_504_flaky | provisioning_504 (0.5) | 8 | 7 | 4 | 4 | 100.0% | 100.0% | 3/4 | 0 | 0.053s | 2.641s |
| provisioning_address | provisioning_address (0.5) | 8 | 5 | 4 | 4 | 100.0% | 100.0% | 1/4 | 0 | 0.044s | 1.951s |
| natural_bad_addresses | — (1.0) | 6 | 5 | 4 | 4 | 100.0% | 100.0% | 3/4 | 0 | 0.054s | 8.996s |
| payment_credit | payment_credit (1.0) | 5 | 0 | 5 | 5 | 100.0% | 100.0% | 0/0 | 0 | 0.059s | — |
| payment_504_outage | payment_504 (1.0) | 5 | 0 | 5 | 5 | 100.0% | 100.0% | 0/5 | 0 | 0.05s | — |
| inventory_stockout | inventory_stockout (1.0) | 5 | 5 | 5 | 5 | 100.0% | 100.0% | 5/5 | 0 | 0.056s | 1.117s |
| provisioning_no_engineer | provisioning_no_engineer (1.0) | 5 | 5 | 5 | 5 | 100.0% | 100.0% | 5/5 | 0 | 0.054s | 1.014s |
| notification_500_flaky | notification_500 (0.5) | 6 | 6 | 3 | 3 | 100.0% | 100.0% | 2/3 | 0 | 0.043s | 2.743s |
| oms_duplicate | oms_duplicate (1.0) | 4 | 0 | 4 | 4 | 100.0% | 100.0% | 0/0 | 0 | 0.038s | — |
| provisioning_no_courier | provisioning_no_courier (1.0) | 4 | 4 | 4 | 4 | 100.0% | 100.0% | 4/4 | 0 | 0.039s | 1.852s |
| provisioning_no_courier_week | provisioning_no_courier_week (1.0) | 4 | 0 | 4 | 4 | 100.0% | 100.0% | 3/4 | 0 | 0.024s | 1.284s |
| payment_lost_response | payment_lost_response (1.0) | 5 | 5 | 5 | 5 | 100.0% | 100.0% | 5/5 | 0 | 0.041s | 2.364s |
| payment_401 | payment_401 (1.0) | 5 | 5 | 5 | 5 | 100.0% | 100.0% | 5/5 | 0 | 0.041s | 2.26s |
| provisioning_delay | provisioning_delay (1.0) | 4 | 4 | 4 | 4 | 100.0% | 100.0% | 4/4 | 0 | 0.223s | 7.046s |
| payment_delay | payment_delay (1.0) | 4 | 4 | 4 | 4 | 100.0% | 100.0% | 4/4 | 0 | 0.101s | 6.16s |
| oms_delay | oms_delay (1.0) | 4 | 4 | 4 | 4 | 100.0% | 100.0% | 4/4 | 0 | 0.088s | 5.27s |

## Notes

- *MTTD* = failure onset → Sentinel detection. For SLA delays the onset is the moment the limit was crossed; the stage watcher catches stages that are still running, and the early-warning row shows how far ahead of the breach Sentinel warned.
- *Duplicate charges* are counted from the payment service's own ledger of real charges, not from Sentinel. `payment_lost_response` charges the card and then loses the reply, so only the shared Idempotency-Key stops the retry charging again.
- *Recoverable* = failures where policy allows an automated fix (retry / re-route / enrich). A persistent outage is recoverable in kind, but correctly ends in escalation once retries are exhausted.
- Flaky scenarios inject the fault with the given probability per request, so retries can genuinely succeed.
