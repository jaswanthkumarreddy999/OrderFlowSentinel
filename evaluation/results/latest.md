# OrderFlow Sentinel — Evaluation Report

Run: 2026-11-30 15:56:59 · seed 42 · 128 orders · 20 scenarios · 206.1s

**Diagnosis engine:** Gemini (gemini-3.5-flash-lite) → rules — 46 incidents diagnosed by Gemini, 45 incidents diagnosed by rules; the LLM agreed with the rule engine on 97.8% of its diagnoses.

Ground truth comes from the simulated services' own failure logs, recorded independently of Sentinel's detection logic.

## Headline metrics

| Metric | Value |
|---|---|
| Detection precision | 100.0% |
| Detection recall | 100.0% |
| Root-cause accuracy (hop + action) | 98.9% |
| Recoverable failures auto-recovered | 78.6% (55/70) |
| Hard failures escalated to a human | 100.0% |
| False-auto-action rate | 0.0% (0/68 automated actions) |
| Orders charged more than once | 0 (of 111 charged, per the payment service's own ledger) |
| MTTD (mean / median) | 0.071s / 0.049s |
| SLA breaches predicted before they happened | 100.0% (12/12), mean lead time 5.76s |
| MTTR for auto-recovered (mean / median) | 2.995s / 2.724s |

## Detection by failure type

| Type | Truth | Detected | TP | FP | FN | Precision | Recall |
|---|---|---|---|---|---|---|---|
| api_error | 50 | 50 | 50 | 0 | 0 | 100.0% | 100.0% |
| rejection | 29 | 29 | 29 | 0 | 0 | 100.0% | 100.0% |
| delay | 12 | 12 | 12 | 0 | 0 | 100.0% | 100.0% |

## Per scenario

| Scenario | Fault (rate) | Orders | Completed | Failures | Incidents | Recall | Root cause | Auto-recovered | False auto | MTTD | MTTR |
|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | — (1.0) | 10 | 10 | 0 | 0 | — | — | 0/0 | 0 | — | — |
| payment_504_flaky | payment_504 (0.5) | 10 | 9 | 6 | 6 | 100.0% | 100.0% | 5/6 | 0 | 0.118s | 3.425s |
| payment_500_flaky | payment_500 (0.5) | 10 | 10 | 6 | 6 | 100.0% | 100.0% | 6/6 | 0 | 0.061s | 3.408s |
| inventory_503_flaky | inventory_503 (0.5) | 10 | 9 | 6 | 6 | 100.0% | 100.0% | 5/6 | 0 | 0.065s | 3.189s |
| inventory_429 | inventory_429 (1.0) | 6 | 6 | 6 | 6 | 100.0% | 100.0% | 6/6 | 0 | 0.046s | 2.337s |
| oms_500_flaky | oms_500 (0.5) | 8 | 7 | 4 | 4 | 100.0% | 100.0% | 3/4 | 0 | 0.069s | 2.303s |
| provisioning_504_flaky | provisioning_504 (0.5) | 8 | 7 | 4 | 4 | 100.0% | 100.0% | 3/4 | 0 | 0.044s | 2.081s |
| provisioning_address | provisioning_address (0.5) | 8 | 5 | 4 | 4 | 100.0% | 100.0% | 1/4 | 0 | 0.043s | 5.96s |
| natural_bad_addresses | — (1.0) | 6 | 5 | 6 | 6 | 100.0% | 100.0% | 5/6 | 0 | 0.051s | 7.032s |
| payment_credit | payment_credit (1.0) | 5 | 0 | 5 | 5 | 100.0% | 100.0% | 0/0 | 0 | 0.035s | — |
| payment_504_outage | payment_504 (1.0) | 5 | 0 | 5 | 5 | 100.0% | 100.0% | 0/5 | 0 | 0.031s | — |
| inventory_stockout | inventory_stockout (1.0) | 5 | 5 | 5 | 5 | 100.0% | 100.0% | 5/5 | 0 | 0.045s | 1.092s |
| provisioning_no_engineer | provisioning_no_engineer (1.0) | 5 | 5 | 5 | 5 | 100.0% | 100.0% | 5/5 | 0 | 0.047s | 0.794s |
| notification_500_flaky | notification_500 (0.5) | 6 | 6 | 3 | 3 | 100.0% | 100.0% | 2/3 | 0 | 0.039s | 1.68s |
| oms_duplicate | oms_duplicate (1.0) | 4 | 0 | 4 | 4 | 100.0% | 100.0% | 0/0 | 0 | 0.033s | — |
| payment_lost_response | payment_lost_response (1.0) | 5 | 4 | 5 | 5 | 100.0% | 80.0% | 4/5 | 0 | 0.04s | 4.028s |
| payment_401 | payment_401 (1.0) | 5 | 5 | 5 | 5 | 100.0% | 100.0% | 5/5 | 0 | 0.042s | 2.81s |
| provisioning_delay | provisioning_delay (1.0) | 4 | 4 | 4 | 4 | 100.0% | 100.0% | 0/0 | 0 | 0.11s | — |
| payment_delay | payment_delay (1.0) | 4 | 4 | 4 | 4 | 100.0% | 100.0% | 0/0 | 0 | 0.236s | — |
| oms_delay | oms_delay (1.0) | 4 | 4 | 4 | 4 | 100.0% | 100.0% | 0/0 | 0 | 0.236s | — |

## Issues found

- Misdiagnosed EVAL-payment_lost_response-003 @ payment (api_error): expected `retry`, got `escalate`

## Notes

- *MTTD* = failure onset → Sentinel detection. For SLA delays the onset is the moment the limit was crossed; the stage watcher catches stages that are still running, and the early-warning row shows how far ahead of the breach Sentinel warned.
- *Duplicate charges* are counted from the payment service's own ledger of real charges, not from Sentinel. `payment_lost_response` charges the card and then loses the reply, so only the shared Idempotency-Key stops the retry charging again.
- *Recoverable* = failures where policy allows an automated fix (retry / re-route / enrich). A persistent outage is recoverable in kind, but correctly ends in escalation once retries are exhausted.
- Flaky scenarios inject the fault with the given probability per request, so retries can genuinely succeed.
