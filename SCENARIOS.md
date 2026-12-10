# OrderFlow Sentinel: the 21 scenarios explained

This guide walks through all 21 scenarios in the dashboard's **Scenarios** tab: the 20 planned
problems, plus one error nobody planned for (scenario 21). For each one it says
what goes wrong, how Sentinel notices, how it decides what to do, what it does, and **who gets which
message**. Read the first part once, then any scenario on its own.

---

## Part 1. How every scenario works

### The order's journey

Every order passes six services, in this order:

```
API Gateway → OMS (order management) → Inventory (stock) → Payment → Provisioning (activation / delivery) → Notification (SMS / email)
```

A scenario switches on one problem (a "fault") in one of these services, sends one real order
through, then switches the problem off. Nothing in the walkthrough is scripted: what you see is
what Sentinel really did.

### Sentinel's five steps

| Step | What happens |
|---|---|
| 1. **Detect** | Every service reports events (started, done, rejected, error). Sentinel spots an error code (500, 503, 504, 429, 401), a rejection ("address invalid", "out of stock"…), or a stage running too slowly. A **stage watcher** also checks running stages every moment, so a slow stage is caught *before* it breaks its time limit (SLA). |
| 2. **Diagnose** | The AI (Gemini, or Claude) reads the order's events and says what went wrong and which fix fits. If the AI is unavailable, Sentinel uses saved answers or its own rule engine. |
| 3. **Check the policy** | A fixed rule book decides how much Sentinel may do alone: **AUTO**, **INFORM** or **ASK** (below). The AI can never override it. |
| 4. **Act** | Sentinel carries out the fix: retry, reroute, fix the address, rebook, refund… |
| 5. **Tell people** | The customer and the responsible person get a plain message. Everything appears in the dashboard's **Inbox** tab. |

### The three autonomy levels

| Level | Meaning | Example |
|---|---|---|
| **AUTO** | Routine and safe. Sentinel fixes it and nobody needs to know. | Retrying a payment after a timeout |
| **INFORM** | Sentinel fixes it, then tells the person responsible (and the customer if it affects them). | Stock taken from the Pune warehouse; warehouse manager informed |
| **ASK** | Too risky to decide alone. Sentinel sends **one YES/NO question** with its recommendation and a deadline. If nobody answers in time (15 minutes), it takes the **safe** option. | Approving a payment 50% over the credit limit |

### The people Sentinel talks to

| Role | Gets messages about |
|---|---|
| **Customer** | Anything that changes their order: new pincode, new slot, new delivery date, delay, refund |
| **Finance team** | Credit-limit overages, refunds |
| **Warehouse manager** | Stock taken from another warehouse, stock released after a cancellation |
| **Field operations lead** | Installation and delivery rebookings |
| **Order desk** | Duplicate orders |
| **Operations lead** | Slow or stuck orders |
| **On-call engineer** | System errors that retries could not fix, and outages (5 orders with the same failure within 5 minutes) |

### What an ASK message looks like

```
Approve a credit overage of $300.00?
What happened: Order ORD-123 from CUST_001 costs $900.00, but the credit limit is $600.00 ...
Sentinel recommends: approve: the customer has a clean order history
Reply YES to approve the charge and complete the order.
Reply NO to decline it and tell the customer how to pay another way.
No answer by 14:35? Sentinel will decline it and tell the customer how to pay another way.
```

**Several at once become one question.** While a question is waiting, more orders with
the same kind of problem join it instead of asking again: the same error at the same
service, credit overages (split by whether Sentinel recommends approving), refunds, or
duplicates. The question lists every order with its own detail and, for money, the total,
so the person sees exactly what one answer covers:

```
Approve credit overages for 12 orders ($3,749.88 in all)?
What happened: These orders are above their customers' credit limits. ...
Orders (12):
  - ORD-101: CUST_001, $149.99 against a $100.00 limit ($49.99 over)
  - ORD-102: CUST_002, $599.99 against a $100.00 limit ($499.99 over)
  ...
Total: $3,749.88
Sentinel recommends: approve: the customer has a clean order history
Reply YES to approve the charge and complete the order (all 12 orders).
Reply NO to decline it and tell the customer how to pay another way (all 12 orders).
```

### Two safety rules that apply everywhere

- **Idempotency key.** Every order carries a unique key. When Sentinel retries, the service sees
  the same key and never does the work twice: no double charge, no duplicate order.
- **If the fix fails, ask.** When an automatic fix does not work (for example, all 3 retries fail),
  Sentinel does not give up silently. It sends the owner one YES/NO question:
  *YES = let Sentinel try once more; NO (or no answer) = keep the order on hold and tell the
  customer it is delayed.*

### Normal confirmation

When an order completes, the Notification service sends the customer the usual confirmation
("Your order has been activated!"). In the tables below, **"normal confirmation"** means the
customer got only that, because the problem was fixed before it affected them.

---

## Part 2. The scenarios ranked

The Scenarios tab has a **Sort by** menu. Two of its options use these rankings:

- **Most common problem first**: how often operations teams meet this problem in Indian
  e-commerce and telecom today.
- **Highest business value first**: how much money or customer trust is at risk if the problem is
  not fixed.

Both are the team's estimates, not measurements. Each scenario has a business name (what an
operations team would call it) and, under it, the same problem in plain words. They live in `simulator/scenarios.py` (`RANKING`).

### By how common the problem is

| # | Scenario | How often | Business value |
|---|---|---|---|
| 1 | [Payment gateway timeout (HTTP 504)](#4-payment-gateway-timeout-http-504) | Very common | Critical |
| 2 | [Invalid delivery pincode (address exception)](#1-invalid-delivery-pincode-address-exception) | Very common | High |
| 3 | [Payment processor failure (HTTP 500)](#11-payment-processor-failure-http-500) | Very common | High |
| 4 | [Order confirmation delivery failure](#7-order-confirmation-delivery-failure) | Very common | Medium |
| 5 | [Orphaned payment: captured, confirmation lost](#5-orphaned-payment-captured-confirmation-lost) | Common | Critical |
| 6 | [Stock-out at the primary fulfilment centre](#2-stock-out-at-the-primary-fulfilment-centre) | Common | High |
| 7 | [Missed courier pickup: delivery SLA at risk](#19-missed-courier-pickup-delivery-sla-at-risk) | Common | High |
| 8 | [Payment latency breaching the SLA](#18-payment-latency-breaching-the-sla) | Common | Medium |
| 9 | [Duplicate order submission](#9-duplicate-order-submission) | Common | High |
| 10 | [Address format exception at the courier](#16-address-format-exception-at-the-courier) | Common | Medium |
| 11 | [Peak-load throttling during a flash sale](#6-peak-load-throttling-during-a-flash-sale) | Occasional | Critical |
| 12 | [Field-service capacity shortfall](#3-field-service-capacity-shortfall) | Occasional | Medium |
| 13 | [Inventory service downtime (HTTP 503)](#12-inventory-service-downtime-http-503) | Occasional | High |
| 14 | [Order capture failure in the OMS (HTTP 500)](#14-order-capture-failure-in-the-oms-http-500) | Occasional | High |
| 15 | [Service activation timeout (HTTP 504)](#13-service-activation-timeout-http-504) | Occasional | Medium |
| 16 | [Order intake latency: OMS SLA breach](#17-order-intake-latency-oms-sla-breach) | Occasional | Low |
| 17 | [Stalled activation: provisioning SLA breach](#10-stalled-activation-provisioning-sla-breach) | Occasional | Low |
| 18 | [Credit limit breach on a B2B order](#8-credit-limit-breach-on-a-b2b-order) | Rare | High |
| 19 | [Expired service-to-service credentials](#15-expired-service-to-service-credentials) | Rare | Critical |
| 20 | [Undeliverable order: refund and cancellation](#20-undeliverable-order-refund-and-cancellation) | Rare | Medium |
| 21 | [Unclassified exception: an error nobody planned for](#21-unclassified-exception-an-error-nobody-planned-for) | Rare | Critical |

### By business value

| # | Scenario | Value | Sentinel's response | Why it matters |
|---|---|---|---|---|
| 1 | [Orphaned payment: captured, confirmation lost](#5-orphaned-payment-captured-confirmation-lost) | Critical | Replaying the original capture | Money is taken but the app shows an error: refunds, double charges and lost trust |
| 2 | [Payment gateway timeout (HTTP 504)](#4-payment-gateway-timeout-http-504) | Critical | Retrying with an idempotency key | Every checkout passes the gateway; each timeout that is not retried is a lost sale |
| 3 | [Peak-load throttling during a flash sale](#6-peak-load-throttling-during-a-flash-sale) | Critical | Throttling, failing over to standby | Sale traffic is the busiest revenue hour; every throttled order is lost |
| 4 | [Expired service-to-service credentials](#15-expired-service-to-service-credentials) | Critical | Refreshing the token, retrying | One expired login between systems stops every payment until it is renewed |
| 5 | [Unclassified exception: an error nobody planned for](#21-unclassified-exception-an-error-nobody-planned-for) | Critical | Escalating to on-call for YES/NO | An unknown error can stop every order at once; catching the first one limits the damage |
| 6 | [Stock-out at the primary fulfilment centre](#2-stock-out-at-the-primary-fulfilment-centre) | High | Re-sourcing from another warehouse | The sale is lost even though another warehouse holds the stock |
| 7 | [Payment processor failure (HTTP 500)](#11-payment-processor-failure-http-500) | High | Retrying with back-off | A processor error at checkout loses the sale unless it is retried at once |
| 8 | [Invalid delivery pincode (address exception)](#1-invalid-delivery-pincode-address-exception) | High | Correcting it, notifying the customer | Wrong pincodes cause failed deliveries and return-to-origin shipping costs |
| 9 | [Duplicate order submission](#9-duplicate-order-submission) | High | Deduplicating, notifying the customer | A double tap can charge twice and ship twice |
| 10 | [Missed courier pickup: delivery SLA at risk](#19-missed-courier-pickup-delivery-sla-at-risk) | High | Rebooking pickup, notifying customer | A missed delivery promise leads to cancellations and support calls |
| 11 | [Order capture failure in the OMS (HTTP 500)](#14-order-capture-failure-in-the-oms-http-500) | High | Resubmitting with the same order ID | Orders fail right at submit, before anything is recorded |
| 12 | [Inventory service downtime (HTTP 503)](#12-inventory-service-downtime-http-503) | High | Retrying after back-off | While stock checks fail, no order can be placed |
| 13 | [Credit limit breach on a B2B order](#8-credit-limit-breach-on-a-b2b-order) | High | Auto-approving ≤10%; else Finance | Large business orders; approving wrongly risks bad debt, refusing loses the deal |
| 14 | [Field-service capacity shortfall](#3-field-service-capacity-shortfall) | Medium | Rescheduling install, notifying | A missed installation means a wasted visit and an unhappy customer |
| 15 | [Undeliverable order: refund and cancellation](#20-undeliverable-order-refund-and-cancellation) | Medium | Refunding, releasing stock, cancelling | The customer must get their money back fast, or they raise a dispute |
| 16 | [Address format exception at the courier](#16-address-format-exception-at-the-courier) | Medium | Normalising the address, resubmitting | The order stalls in an exceptions queue for a person to retype the address |
| 17 | [Order confirmation delivery failure](#7-order-confirmation-delivery-failure) | Medium | Re-sending the confirmation | No confirmation makes customers call support or order again |
| 18 | [Service activation timeout (HTTP 504)](#13-service-activation-timeout-http-504) | Medium | Retrying the activation | The order is paid for but the service is not switched on |
| 19 | [Payment latency breaching the SLA](#18-payment-latency-breaching-the-sla) | Medium | Updating customer, alerting ops | Slow payments worry customers into retrying or giving up |
| 20 | [Stalled activation: provisioning SLA breach](#10-stalled-activation-provisioning-sla-breach) | Low | Updating customer, alerting ops | Activation completes late; the customer only needs an update |
| 21 | [Order intake latency: OMS SLA breach](#17-order-intake-latency-oms-sla-breach) | Low | Updating customer, alerting ops | Orders still complete, only later than the promised time |

### Quick view: who hears about what

| # | Scenario | Level | Customer gets | Staff told / asked |
|---|---|---|---|---|
| 1 | Wrong pincode | AUTO + customer told | "We corrected the pincode…" | — |
| 2 | Sold out at one warehouse | INFORM | normal confirmation | Warehouse manager (informed) |
| 3 | No engineer for the slot | INFORM | "Your installation slot is updated…" | Field operations lead (informed) |
| 4 | Payment gateway timeout | AUTO | normal confirmation | — |
| 5 | Charged, reply lost | AUTO | normal confirmation | — |
| 6 | Flash-sale overload | AUTO | normal confirmation | — |
| 7 | Confirmation missing | AUTO | the confirmation, resent | — |
| 8 | Over the credit limit | ASK | "We are confirming your payment…" | Finance (YES/NO) |
| 9 | Duplicate order | INFORM | "We kept your first order…" | Order desk (informed) |
| 10 | Activation stuck | INFORM | "Taking a little longer…" | Operations lead (informed) |
| 11 | Payment processor crash | AUTO | normal confirmation | — |
| 12 | Stock system down | AUTO | normal confirmation | — |
| 13 | Activation gateway timeout | AUTO | normal confirmation | — |
| 14 | Order system error | AUTO | normal confirmation | — |
| 15 | Expired service login | AUTO | normal confirmation | — |
| 16 | Address format rejected | AUTO | normal confirmation (plus a pincode note if the pincode changed) | — |
| 17 | Order intake slow | INFORM | "Taking a little longer…" | Operations lead (informed) |
| 18 | Payment slow | INFORM | "Taking a little longer…" | Operations lead (informed) |
| 19 | Courier misses the date | INFORM | "We booked the next pickup…" | Field operations lead (informed) |
| 20 | No courier all week | INFORM / ASK | "Cancelled and refunded…" | Finance + warehouse (informed); Finance YES/NO above the refund limit |
| 21 | Brand-new error | ASK | "Your order is delayed while our team looks into a problem…" (if not fixed) | On-call engineer (YES/NO) |

---

## Part 3. Each scenario in detail

The numbers below are the **demo order** (the default sort in the Scenarios tab).

### 1. Invalid delivery pincode (address exception)

*In plain words: Wrong pincode on the delivery address.*

**Most common #2 · Very common · Business value #8 · High · Level: AUTO (fixed alone; the customer is told the new pincode)**

- **The problem.** The customer typed the town correctly but the pincode wrong. The demo order goes
  to *"9 Temple Road, Tirupati, 110001"*: 110001 is a Delhi pincode, not Tirupati.
- **Fault switched on.** None. The wrong address alone makes provisioning reject the order.
- **Without Sentinel.** The order bounces back as "address invalid" and waits in an exceptions queue
  until an agent fixes it by hand, often a day later.
- **How Sentinel detects it.** Provisioning sends an `order_rejected` event saying the address
  failed validation, marked *fixable*.
- **How it decides.** The AI reads the address into street, town and pincode. Sentinel looks up the
  correct pincode for the town with India Post (517501 for Tirupati). Correcting a pincode is safe,
  so the policy allows it.
- **What it does.** Resubmits the order **once** with *"9 Temple Road, Tirupati, 517501"*. The
  order completes.

| Who | Message |
|---|---|
| Customer | "We corrected the pincode on your order …: 110001 does not match Tirupati, so we used 517501. Delivery address: 9 Temple Road, Tirupati, 517501. Your order is going ahead. If this is not right, please contact us to correct it." (information only) |
| Staff | Nobody needs to act. |

- **If it cannot be fixed.** If the text is not an address at all, the town is ambiguous (for
  example several towns called Rampur), or the corrected order is still rejected, Sentinel does not
  guess. It asks the field operations lead YES/NO: try once more, or hold the order and tell the
  customer it is delayed.

### 2. Stock-out at the primary fulfilment centre

*In plain words: Item sold out at the nearest warehouse.*

**Most common #6 · Common · Business value #6 · High · Level: INFORM**

- **The problem.** The order is routed to the Mumbai warehouse, which has none left; the Pune
  warehouse still has stock.
- **Fault switched on.** `inventory_stockout`.
- **Without Sentinel.** "Sorry, out of stock". The order is cancelled or backordered and the sale
  is often lost.
- **How Sentinel detects it.** Inventory rejects the order: *"Out of stock at the Mumbai
  warehouse"*.
- **How it decides.** It is a local stock-out, not a missing product. Reserving elsewhere happens
  before payment and can be undone, so it is allowed.
- **What it does.** Reserves the item at the Pune warehouse; the order continues to payment and
  completes.

| Who | Message |
|---|---|
| Customer | Normal confirmation. Which warehouse ships the order does not matter to them. |
| Warehouse manager | "Order sourced from another warehouse. Order …: Out of stock at the Mumbai warehouse … Done: reserved at Pune warehouse. No action needed." |

- **If it cannot be fixed.** If no other warehouse has stock, the warehouse manager gets a YES/NO
  question.

### 3. Field-service capacity shortfall

*In plain words: No engineer free for the installation slot.*

**Most common #12 · Occasional · Business value #14 · Medium · Level: INFORM**

- **The problem.** A broadband installation was booked for *today, 2–4 PM*, but no engineer is
  free.
- **Fault switched on.** `provisioning_no_engineer`.
- **Without Sentinel.** Nobody turns up and nobody calls; the order stalls until the customer
  complains.
- **How Sentinel detects it.** Provisioning rejects the activation: no engineer for the booked
  slot.
- **How it decides.** The order itself is fine; only the appointment must move. The policy lets
  Sentinel rebook on its own if the new slot is **within 48 hours**.
- **What it does.** Reads the engineer calendar, books the earliest free slot (*tomorrow,
  10 AM–12 PM*) and activates the order.

| Who | Message |
|---|---|
| Customer | "Your installation slot for order … is updated: no engineer was free for today, 2-4 PM, so we booked tomorrow, 10 AM-12 PM. Nothing to do; if this time does not suit you, please contact us." |
| Field operations lead | "Installation rebooked by Sentinel. Order …: No engineer for the booked slot (today, 2-4 PM). Done: rebooked for tomorrow, 10 AM-12 PM. No action needed." |

- **If it cannot be fixed.** No engineer within 48 hours: moving the appointment further is the
  customer's call, so the field operations lead is asked YES/NO.

### 4. Payment gateway timeout (HTTP 504)

*In plain words: Payment gateway times out.*

**Most common #1 · Very common · Business value #2 · Critical · Level: AUTO**

- **The problem.** The payment gateway does not answer in time (HTTP 504) during a short blip.
- **Fault switched on.** `payment_504`, half of calls fail.
- **Without Sentinel.** A spinning checkout, then "payment failed, try again". The customer
  retries (and may pay twice) or gives up.
- **How Sentinel detects it.** The 504 error event from payment, within a fraction of a second.
- **How it decides.** A temporary gateway timeout. Retrying is safe because every retry carries the
  order's idempotency key.
- **What it does.** Retries up to 3 times, waiting 1 s then 2 s. The payment goes through once.

| Who | Message |
|---|---|
| Customer | Normal confirmation. They never see the error. |
| Staff | Nobody. |

- **If it cannot be fixed.** All retries fail: the on-call engineer gets a YES/NO question. If
  5 orders hit the same error within 5 minutes, the on-call engineer is also told *"Possible outage
  in payment"*.

### 5. Orphaned payment: captured, confirmation lost

*In plain words: Charged, but the app shows an error.*

**Most common #5 · Common · Business value #1 · Critical · Level: AUTO**

- **The problem.** The card **was charged**, but the reply was lost on the way back, so the order
  looks failed.
- **Fault switched on.** `payment_lost_response`.
- **Without Sentinel.** Money leaves the account but the order says "failed". Retrying risks a
  double charge; refunds and angry calls follow.
- **How Sentinel detects it.** The timeout from payment.
- **How it decides.** Retry, with the **same** idempotency key the first charge used.
- **What it does.** Payment recognises the key and **replays the first charge** instead of charging
  again. The order completes with exactly one charge, checked against payment's own ledger.

| Who | Message |
|---|---|
| Customer | Normal confirmation. Charged once. |
| Staff | Nobody. |

- **If it cannot be fixed.** As in scenario 4: the on-call engineer is asked YES/NO.

### 6. Peak-load throttling during a flash sale

*In plain words: Flash-sale traffic overloads stock checks.*

**Most common #11 · Occasional · Business value #3 · Critical · Level: AUTO**

- **The problem.** During a sale the stock service rate-limits callers (HTTP 429, "too many
  requests").
- **Fault switched on.** `inventory_429`.
- **Without Sentinel.** "Something went wrong" at checkout in the busiest hour of the year.
- **How Sentinel detects it.** The 429 response from inventory.
- **How it decides.** Overload, not an outage. Throttling and switching to the standby is allowed.
- **What it does.** Waits briefly, then sends the stock check to the **standby inventory
  service**. The order completes.

| Who | Message |
|---|---|
| Customer | Normal confirmation. |
| Staff | Nobody. |

- **If it cannot be fixed.** No standby configured or it also fails: the on-call engineer is asked
  YES/NO.

### 7. Order confirmation delivery failure

*In plain words: Order placed, but no confirmation message.*

**Most common #4 · Very common · Business value #17 · Medium · Level: AUTO**

- **The problem.** The order succeeded, but the SMS/email service crashed (HTTP 500) before sending
  the confirmation.
- **Fault switched on.** `notification_500`, half of calls fail.
- **Without Sentinel.** The customer thinks the order failed and orders again, or calls "where is
  my order?".
- **How Sentinel detects it.** The 500 error from the notification service.
- **How it decides.** Only the message is missing; the order is fine. A message is safe to send
  again.
- **What it does.** Resends the confirmation (with back-off).

| Who | Message |
|---|---|
| Customer | The order confirmation, resent. |
| Staff | Nobody. |

- **If it cannot be fixed.** The on-call engineer is asked YES/NO.

### 8. Credit limit breach on a B2B order

*In plain words: Payment declined: over the credit limit.*

**Most common #18 · Rare · Business value #13 · High · Level: ASK**

- **The problem.** A business customer's order costs more than their approved credit. The demo
  order is **50% over**.
- **Fault switched on.** `payment_credit`.
- **Without Sentinel.** "Payment declined" with no explanation, while an agent digs through logs.
- **How Sentinel detects it.** Payment rejects the order and states the total and the limit.
- **How it decides.** It measures how far over the limit the order is and checks the customer's
  earlier orders.
  - **Up to 10% over:** Sentinel approves, completes the order and **informs** Finance.
  - **More than 10% over (this demo):** too risky to decide alone, so it **asks** Finance.
- **What it does (this demo).** Sends Finance one YES/NO question and tells the customer the
  payment is being confirmed.

| Who | Message |
|---|---|
| Customer | "Thanks for your order …. We are confirming your payment and will update you shortly. No action is needed from you." |
| Finance team | **"Approve a credit overage of $…?"** What happened (total vs limit), Sentinel's recommendation (approve if the customer has a clean history, otherwise decline), *Reply YES to approve and complete it / Reply NO to decline it and tell the customer how to pay another way.* |

- **After the answer.**
  - **YES:** Sentinel charges with the approved overage and completes the order.
  - **NO, or no answer in 15 minutes (safe default):** the customer gets *"We couldn't complete
    payment of $… for order …: it is above your credit limit. Nothing has been charged. Reply PAY
    to get a link to pay another way, or CANCEL to cancel the order."*
  - **Small overage (≤10%):** Finance gets *"Credit overage approved by Sentinel … The order is
    complete. No action needed unless you disagree."*

### 9. Duplicate order submission

*In plain words: Customer submitted the order twice.*

**Most common #9 · Common · Business value #9 · High · Level: INFORM**

- **The problem.** A double click or app retry sends the same order twice; order management
  rejects the second as a duplicate.
- **Fault switched on.** `oms_duplicate`. The walkthrough first places a genuine order, then the
  copy.
- **Without Sentinel.** Two charges and two shipments, or the wrong order gets cancelled.
- **How Sentinel detects it.** Order management rejects the order as a duplicate.
- **How it decides.** It looks for an **earlier, identical, accepted** order from the same
  customer within the last 10 minutes.
- **What it does.** Keeps the first order and closes the copy, which was never charged.

| Who | Message |
|---|---|
| Customer | "It looks like you placed the same order twice. We kept your first order … and cancelled the copy …. You were charged only once. No action is needed from you." |
| Order desk | "Duplicate order closed by Sentinel. Order … was an identical copy of … from the same customer. Kept …, closed … (never charged), and told the customer." |

- **If there is no earlier order.** Then it may be a genuine order, so the order desk is asked
  **"Resubmit an order flagged as a duplicate?"** YES = resubmit as a new order. NO or no answer =
  keep it cancelled and tell the customer *"… we did not process it twice. Nothing was charged.
  Reply ORDER if you did want a second one."*

### 10. Stalled activation: provisioning SLA breach

*In plain words: Activation stuck past its SLA.*

**Most common #17 · Occasional · Business value #20 · Low · Level: INFORM**

- **The problem.** Provisioning hangs mid-activation and is heading past its 8-second limit.
- **Fault switched on.** `provisioning_delay`.
- **Without Sentinel.** The order shows "processing" forever and nobody notices until the customer
  calls.
- **How Sentinel detects it.** The stage watcher learns how long activation normally takes from
  healthy orders and **warns several seconds before the SLA is breached**, while the order is still
  running. Then it flags the breach.
- **How it decides.** Nothing is broken, only slow. Retrying would not help; keeping people
  informed does.
- **What it does.** Updates the customer, informs the operations lead and watches the order
  through.

| Who | Message |
|---|---|
| Customer | "Your order … is taking a little longer than usual at the Provisioning step. We are on it and will confirm as soon as it is done. No action is needed from you." Then the normal confirmation. |
| Operations lead | "Slow Provisioning: Sentinel is handling it. Order …: …. The customer has been updated and Sentinel is watching the order through." |
| On-call engineer | Only if 5 or more orders are slow at the same stage within 5 minutes: "Possible slowdown in provisioning". |

- **If it stays stuck.** The operations lead gets *"Order still stuck at Provisioning … Please
  investigate."*

### 11. Payment processor failure (HTTP 500)

*In plain words: Payment processor crashes mid-checkout.*

**Most common #3 · Very common · Business value #7 · High · Level: AUTO**

- **The problem.** The payment processor throws an internal error (HTTP 500).
- **Fault switched on.** `payment_500`, half of calls fail.
- **Without Sentinel.** "Something went wrong" at the last step; the customer gives up or is unsure
  whether they paid.
- **How Sentinel detects it.** The 500 error from payment.
- **How it decides.** An internal error that is often temporary. Retry is safe thanks to the
  idempotency key.
- **What it does.** Retries with back-off; the order completes.

| Who | Message |
|---|---|
| Customer | Normal confirmation. |
| Staff | Nobody. |

- **If it cannot be fixed.** The on-call engineer is asked YES/NO.

### 12. Inventory service downtime (HTTP 503)

*In plain words: Stock system briefly unavailable.*

**Most common #13 · Occasional · Business value #12 · High · Level: AUTO**

- **The problem.** The inventory service is restarting or overloaded for a few seconds (HTTP 503).
- **Fault switched on.** `inventory_503`, half of calls fail.
- **Without Sentinel.** Orders placed in those seconds are lost.
- **How Sentinel detects it.** The 503 error from inventory.
- **How it decides.** Temporarily unavailable. Checking stock has no side effects, so a retry is
  safe.
- **What it does.** Waits 1 second and retries; the order completes.

| Who | Message |
|---|---|
| Customer | Normal confirmation. |
| Staff | Nobody. |

- **If it cannot be fixed.** The on-call engineer is asked YES/NO.

### 13. Service activation timeout (HTTP 504)

*In plain words: Activation gateway doesn't respond.*

**Most common #15 · Occasional · Business value #18 · Medium · Level: AUTO**

- **The problem.** The network activation gateway times out (HTTP 504) during maintenance or peak
  load.
- **Fault switched on.** `provisioning_504`, half of calls fail.
- **Without Sentinel.** The SIM or broadband line stays inactive in a fallout queue until someone
  resubmits it.
- **How Sentinel detects it.** The 504 error from provisioning.
- **How it decides.** A gateway timeout, not a problem with the order. Retry with the same key.
- **What it does.** Retries; activation succeeds.

| Who | Message |
|---|---|
| Customer | Normal confirmation. |
| Staff | Nobody. |

- **If it cannot be fixed.** The on-call engineer is asked YES/NO.

### 14. Order capture failure in the OMS (HTTP 500)

*In plain words: Order system errors on submit.*

**Most common #14 · Occasional · Business value #11 · High · Level: AUTO**

- **The problem.** Order management loses its database connection for a moment (HTTP 500).
- **Fault switched on.** `oms_500`, half of calls fail.
- **Without Sentinel.** The "Place order" button shows an error; the order never exists.
- **How Sentinel detects it.** The 500 error from order management.
- **How it decides.** Temporary. The same order id is reused, so no duplicate is created.
- **What it does.** Resubmits; the order flows through the whole pipeline.

| Who | Message |
|---|---|
| Customer | Normal confirmation. |
| Staff | Nobody. |

- **If it cannot be fixed.** The on-call engineer is asked YES/NO.

### 15. Expired service-to-service credentials

*In plain words: Login between systems has expired.*

**Most common #19 · Rare · Business value #4 · Critical · Level: AUTO**

- **The problem.** The access token one service uses to call payment has expired (HTTP 401).
- **Fault switched on.** `payment_401`.
- **Without Sentinel.** Every order fails at payment until an engineer renews the credentials by
  hand.
- **How Sentinel detects it.** The 401 error from payment.
- **How it decides.** An expired token, not a declined payment. Refreshing a token is safe and
  changes nothing else.
- **What it does.** Gets a fresh token from the identity service and retries; the order completes.

| Who | Message |
|---|---|
| Customer | Normal confirmation. |
| Staff | Nobody. |

- **If it cannot be fixed.** The on-call engineer is asked YES/NO.

### 16. Address format exception at the courier

*In plain words: Courier system rejects the address format.*

**Most common #10 · Common · Business value #16 · Medium · Level: AUTO**

- **The problem.** The address *"12 MG Road, Mumbai 400001"* is correct, but the courier system
  wants a stricter format (separators, pincode position).
- **Fault switched on.** `provisioning_address`.
- **Without Sentinel.** An agent re-keys the address by hand, delaying dispatch.
- **How Sentinel detects it.** Provisioning rejects the address, marked *fixable*.
- **How it decides.** Parses the address and checks the pincode with India Post. Normalising the
  format and resubmitting once is safe.
- **What it does.** Resubmits *"12 MG Road, Mumbai, 400001"*.

| Who | Message |
|---|---|
| Customer | Normal confirmation. 400001 really is Mumbai's pincode, so only the format changed and there is nothing to tell them. If the pincode had been wrong, they would get the pincode message from scenario 1. |
| Staff | Nobody. |

- **If it cannot be fixed.** The injected fault also rejects about half of corrected resubmits;
  then the field operations lead is asked YES/NO.

### 17. Order intake latency: OMS SLA breach

*In plain words: Order system slow to accept orders.*

**Most common #16 · Occasional · Business value #21 · Low · Level: INFORM**

- **The problem.** A queue backlog makes order intake slower than its 5-second SLA.
- **Fault switched on.** `oms_delay`.
- **Without Sentinel.** Checkout hangs after "Place order"; nobody notices until customers abandon.
- **Detect, decide, act.** Same as scenario 10, at the OMS step: early warning, customer update,
  operations lead informed, order watched through.

| Who | Message |
|---|---|
| Customer | "Your order … is taking a little longer than usual at the OMS step …" then the normal confirmation. |
| Operations lead | "Slow OMS: Sentinel is handling it …" |
| On-call engineer | Only if 5 or more slow orders in 5 minutes. |

### 18. Payment latency breaching the SLA

*In plain words: Payment takes too long to confirm.*

**Most common #8 · Common · Business value #19 · Medium · Level: INFORM**

- **The problem.** The payment provider is degraded: it answers, but slower than its 8-second SLA.
- **Fault switched on.** `payment_delay`.
- **Without Sentinel.** "Processing payment…" for far too long; customers abandon checkout.
- **Detect, decide, act.** Same as scenario 10, at the Payment step.

| Who | Message |
|---|---|
| Customer | "Your order … is taking a little longer than usual at the Payment step …" then the normal confirmation. |
| Operations lead | "Slow Payment: Sentinel is handling it …" |
| On-call engineer | Only if 5 or more slow orders in 5 minutes. |

### 19. Missed courier pickup: delivery SLA at risk

*In plain words: Courier can't collect it on the promised date.*

**Most common #7 · Common · Business value #10 · High · Level: INFORM**

- **The problem.** The courier partner has no pickup capacity on the planned day.
- **Fault switched on.** `provisioning_no_courier`.
- **Without Sentinel.** The paid order misses its date with no news; the customer chases it or
  cancels.
- **How Sentinel detects it.** Provisioning rejects the delivery: no courier on the promised date.
- **How it decides.** A plain retry will not help, but a later pickup will. A customer would rather
  wait a little than lose the order, so Sentinel rebooks if a pickup is free **within 3 days**.
  It does **not** cancel.
- **What it does.** Books the earliest pickup and completes the order.

| Who | Message |
|---|---|
| Customer | "Good news about order …: our courier couldn't collect it on the planned day, so we booked the next pickup (…). It will arrive about 1 day later than promised. Sorry for the wait. No action is needed from you." |
| Field operations lead | "Delivery rebooked by Sentinel. Order …: … Booked the next courier pickup (…, 1 day late) and told the customer. No action needed." |

- **If it cannot be fixed.** Nothing free within 3 days: Sentinel moves to scenario 20.

### 20. Undeliverable order: refund and cancellation

*In plain words: No courier can deliver it this week.*

**Most common #20 · Rare · Business value #15 · Medium · Level: INFORM (ASK above the refund limit)**

- **The problem.** A courier strike or closed region: nothing can collect the order this week.
- **Fault switched on.** `provisioning_no_courier_week`.
- **Without Sentinel.** Money and stock stay locked for days; an agent refunds by hand after the
  customer complains.
- **How Sentinel detects it.** The delivery rejection. It first tries to rebook (scenario 19) and
  finds no pickup within 3 days.
- **How it decides.** The order cannot arrive in reasonable time, so the customer should get their
  money back. Refunds **up to $500** are automatic; above that, Finance decides.
- **What it does (within the limit).** Undoes the order in reverse, each step safe to repeat:
  **refund → release the stock → cancel the order**.

| Who | Message |
|---|---|
| Customer | "We're sorry: no courier can deliver order … in the coming days. We have cancelled it and refunded $…; it will reach your account in 3–5 working days. No action is needed from you." |
| Finance team | "Refund issued by Sentinel. Order … could not be delivered (…). Sentinel refunded $… because …. Steps: refunded …; stock released at the …; order cancelled." |
| Warehouse manager | "Stock released after a cancelled delivery. Order …: refunded …; stock released …; order cancelled." |

- **Above the refund limit.** The customer is told *"Your order … is delayed: we are arranging
  delivery and will update you shortly."* Finance is asked **"Refund $… for an order we cannot
  deliver?"** YES = refund, release stock and cancel (then the messages above). NO or no answer =
  keep the order on hold, and the operations lead is told *"Undeliverable order kept on hold …
  please arrange delivery or a decision with the customer."*

### 21. Unclassified exception: an error nobody planned for

*In plain words: A brand-new error nobody planned for.*

**Most common #21 · Rare · Business value #5 · Critical · Level: ASK**

This scenario shows what happens when something goes wrong that is **not** one of the 20 above.

- **The problem.** The payment provider changed its API overnight. It now rejects every order
  with **HTTP 422** *"Unprocessable Entity: provider now requires field 'mandate_ref'"*. Nobody
  wrote a rule, a playbook or a policy for this error, on purpose.
- **Fault switched on.** `payment_unknown_422`.
- **Without Sentinel.** Every order fails at payment until someone spots the pattern in the logs,
  often hours later.
- **How Sentinel detects it.** Exactly like any other error: an `api_error` event with a status
  code. Sentinel does not need to know an error in advance to notice it.
- **How it decides.**
  - The AI reads the order's events and explains the cause (for example "the provider changed its
    API"). The rule engine finds **no matching rule**: *"Unknown failure, no matching rule in
    knowledge base."*
  - Even if the AI suggests a retry, Sentinel overrules it: a 4xx error (other than an expired
    login or a rate limit) means the service refused the request itself, so sending it again
    unchanged cannot help.
  - **No policy** covers this failure, so the default applies: **ask a person**.
- **What it does.** Sends the on-call engineer one YES/NO question with the diagnosis filled in.
  It does not retry, change or cancel anything on its own.

| Who | Message |
|---|---|
| On-call engineer | **"Decision needed: order … at payment"**. What happened (the 422 error and the AI's diagnosis), Sentinel's recommendation, *Reply YES to let Sentinel try the payment step once more now / Reply NO to keep the order on hold and tell the customer it is delayed.* |
| Customer | Nothing yet. After the answer, if the order still cannot go through: "Your order … is delayed while our team looks into a problem. We will update you. No action is needed from you." |
| On-call engineer | If 5 orders hit the same error within 5 minutes: "Possible outage in payment". |

- **After the answer.**
  - **YES** (typically after the engineer has fixed the cause): Sentinel tries the payment once
    more. If it goes through, the order completes; if not, the customer is told it is delayed.
  - **NO, or no answer in 15 minutes:** the order is kept on hold and the customer is told it is
    delayed.
- **Afterwards.** The AI's diagnosis is saved, so the same error is recognised again even when the
  AI is unavailable. To let Sentinel fix this error alone in future, a developer adds a rule and a
  policy for it, and it becomes a planned scenario.

### What about other errors that are not in this guide?

Scenario 21 is one example; any unplanned error goes the same way:

1. **Detected anyway.** Sentinel looks for three general signs, not for named faults: any error
   code from any service, any rejection whatever its reason, and any stage that is too slow or
   stuck (which also catches a service that crashes and goes silent).
2. **Explained by the AI**, with three guards: an answer naming an unknown service or action is
   thrown away; below 50% confidence the answer becomes "ask a person"; a stage that is still
   running is never retried.
3. **Policy default is ASK.** If no policy covers the failure and the fix, Sentinel asks the owner:
   the on-call engineer for system errors; for a rejection, the owner of that step (Finance for
   payment, warehouse for inventory, field operations for provisioning, order desk for OMS).
4. **Nothing is lost.** The customer is told if their order is delayed, and every step is in the
   audit trail.

Two limits: Sentinel only sees the events services send, so a service that reports success but did
the wrong thing (for example shipped the wrong item) is not caught. And a new kind of error is never
fixed automatically the first time; that needs a rule and a policy first.

---

## Part 4. Running a scenario yourself

1. Start everything: `py run.py` (the dashboard opens at http://localhost:3000).
2. Open the **Scenarios** tab. Use **Sort by** to order the list by demo order, how common the
   problem is, business value, pipeline stage, outcome or name.
3. Pick a scenario and press **Run it live**. You see each step as it happens: the fault, the
   detection, the AI's diagnosis, the policy decision, the fix and the result.
4. Open the **Inbox** tab to read every message sent to the customer and staff. For an ASK
   scenario, answer YES or NO there and watch Sentinel carry it out.

The thresholds can be changed with environment variables: `SENTINEL_CREDIT_AUTO_OVERAGE`
(default 10%), `SENTINEL_REFUND_AUTO_LIMIT` ($500), `SENTINEL_DUPLICATE_WINDOW_S` (600 s),
`SENTINEL_OUTAGE_ORDERS` (5) and `SENTINEL_APPROVAL_TIMEOUT_S` (900 s).
