# sentinel/analysis/llm_root_cause.py
# LLM root-cause agent: an LLM (Claude, else Gemini) reads the failing order's full event timeline
# and produces a diagnosis (failing hop, cause, evidence, confidence,
# recommended action) as schema-validated JSON.
#
# Safety layers around the model:
#   1. Structured output — the response must match the JSON schema.
#   2. Validation — unknown services/actions are rejected → rule fallback.
#   3. Low confidence (< 0.5) is downgraded to "escalate" (don't guess).
#   4. The policy engine still decides whether any action may run automatically.
#   5. Any API problem → a saved answer for the same failure signature is
#      replayed (sentinel/llm_memory.py); with none saved, the rule-based
#      knowledge base answers instead.

import asyncio
import re
import time
from typing import List

from sentinel import llm, llm_memory
from sentinel.telemetry.models import (
    DetectedFailure, FailureType, OrderEvent, ResolutionAction, RootCause,
)
from sentinel.analysis.root_cause_agent import root_cause_agent as rule_agent

SERVICES = ["api_gateway", "oms", "inventory", "payment", "provisioning", "notification"]
ACTIONS = [a.value for a in ResolutionAction if a != ResolutionAction.NONE]
MIN_CONFIDENCE = 0.5
PLAYBOOK = {ResolutionAction.CREDIT_REVIEW, ResolutionAction.CLOSE_DUPLICATE,
            ResolutionAction.EXPEDITE, ResolutionAction.CANCEL_REFUND,
            ResolutionAction.REBOOK_DELIVERY}

SYSTEM_PROMPT = """You are the root-cause analysis agent inside OrderFlow Sentinel, a reliability layer \
for a multi-service order pipeline: api_gateway → oms → inventory → payment → provisioning → notification.

For one detected failure you receive the failure record and the order's full event timeline. Identify \
which hop actually failed, the most probable cause, the evidence in the timeline that supports it, \
how confident you are (0 to 1), and the single best next action.

Actions:
- retry: transient error (5xx, timeout); safe because retries carry idempotency keys. This includes \
a payment timeout where the charge may already have gone through: the payment service recognises \
the repeated idempotency key and replays the first result instead of charging again, so a retry \
cannot double-charge.
- reroute: rate limit (429) or an overloaded instance; send traffic to a fallback instance.
- token_refresh: authentication/authorisation failure (401/403).
- enrich_resubmit: a fixable data problem (e.g. a malformed address or wrong pincode); correct it and resubmit.
- alternate_source: the item is out of stock at the warehouse that received the order; reserve it at \
another warehouse (nothing has been charged yet).
- reschedule: no field engineer is free for the booked installation slot; rebook the earliest slot \
with an engineer and tell the customer.
- credit_review: payment declined over the credit limit; Sentinel approves a small overage itself \
and informs Finance, and asks Finance only for a large one.
- close_duplicate: the order was rejected as a duplicate; Sentinel keeps the earlier identical \
order, closes the copy and tells the customer.
- expedite: a stage is running past its SLA; Sentinel updates the customer, informs the operations \
lead and watches the order through.
- rebook_delivery: no courier can collect the order on the promised date; Sentinel books the next \
pickup and tells the customer the new date (it refunds only if nothing can deliver within days).
- cancel_refund: the order cannot be delivered at all; Sentinel refunds, releases the stock, \
cancels and tells the customer.
- escalate: only when none of the above fits or you are unsure.

Act like an experienced operations agent: prefer the action a capable human operator would take \
on their own. A separate policy engine decides how much may run without a person (it informs \
the right people, and asks for approval only when the risk is high), so recommend what is right. Base the evidence only on what the timeline shows; say so when evidence \
is thin, and lower your confidence accordingly. Keep cause, evidence and reasoning to one or two \
plain sentences each, written for an on-call operator."""

SCHEMA = {
    "type": "object",
    "properties": {
        "failing_hop":      {"type": "string", "enum": SERVICES},
        "cause":            {"type": "string"},
        "evidence":         {"type": "string"},
        "confidence":       {"type": "number"},
        "suggested_action": {"type": "string", "enum": ACTIONS},
        "reasoning":        {"type": "string"},
    },
    "required": ["failing_hop", "cause", "evidence", "confidence", "suggested_action", "reasoning"],
    "additionalProperties": False,
}

# Same failure signature → same diagnosis. Avoids paying for identical calls
# when one outage hits many orders (each order still gets its own record).
_CACHE_TTL_S = 600
_cache: dict = {}
# A diagnosis already being asked for: orders with the same failure arriving at the
# same moment wait for that one answer instead of each calling the LLM.
_pending: dict = {}


def forget_recent():
    """Drop reused diagnoses (on reset), so Sentinel starts from zero."""
    _cache.clear()


def _signature(f: DetectedFailure) -> tuple:
    msg = (f.error_msg or "").lower()
    msg = re.sub(r"'[^']*'", "'…'", msg)          # quoted values (addresses, ids)
    msg = re.sub(r"[\d.,$₹]+", "#", msg)           # numbers, amounts, timings
    return (f.failure_type.value, f.service, f.error_code, msg[:160])


def signature_key(f: DetectedFailure) -> str:
    """The failure signature as a string — the key for saved LLM answers."""
    return " | ".join(str(x) for x in _signature(f))


def _timeline(events: List[OrderEvent], limit: int = 25) -> str:
    if not events:
        return "(no events recorded)"
    t0 = events[0].timestamp
    lines = []
    for e in events[-limit:]:
        parts = [f"+{e.timestamp - t0:6.2f}s", f"{e.service:<12}", e.event]
        if e.status_code:
            parts.append(f"status={e.status_code}")
        if e.elapsed_seconds is not None:
            parts.append(f"own_time={e.elapsed_seconds:.2f}s")
        if e.error:
            parts.append(f"error={e.error!r}")
        if e.reason:
            parts.append(f"reason={e.reason!r}")
        lines.append("  ".join(parts))
    return "\n".join(lines)


def _prompt(f: DetectedFailure, events: List[OrderEvent], rules: RootCause) -> str:
    return f"""Detected failure:
  type: {f.failure_type.value}
  service: {f.service}
  error_code: {f.error_code}
  message: {f.error_msg}

Order event timeline (oldest first):
{_timeline(events)}

The rule-based knowledge base suggests: {rules.suggested_action.value} — "{rules.cause}"
Agree or disagree based on the evidence."""


def _from_rules(rules: RootCause, why: str) -> RootCause:
    return rules.model_copy(update={"source": "rules", "fallback_reason": why,
                                    "rule_action": rules.suggested_action})


async def analyse(failure: DetectedFailure, events: List[OrderEvent]) -> RootCause:
    """Diagnose with an LLM; replay a saved answer or fall back to the rules on any problem."""
    rules = rule_agent.analyse(failure)
    if not llm.enabled():
        return _replay_or_rules(failure, rules, llm.unavailable_reason())

    sig = _signature(failure)
    hit = _cache.get(sig)
    if hit and time.time() - hit[0] < _CACHE_TTL_S:
        return hit[1].model_copy(update={"order_id": failure.order_id, "cached": True})
    if sig in _pending:                      # the same failure is being diagnosed right now
        rc = await asyncio.shield(_pending[sig])
        if rc.source != "rules":
            return rc.model_copy(update={"order_id": failure.order_id, "cached": True})
        return _from_rules(rules, rc.fallback_reason or "LLM unavailable")

    future = asyncio.get_running_loop().create_future()
    _pending[sig] = future
    try:
        rc = await _ask_llm(failure, events, rules, sig)
    except BaseException as e:
        future.set_result(_from_rules(rules, f"{type(e).__name__}: {e}"))
        raise
    finally:
        _pending.pop(sig, None)
    if not future.done():
        future.set_result(rc)
    return rc


async def _ask_llm(failure: DetectedFailure, events: List[OrderEvent], rules: RootCause,
                   sig: tuple) -> RootCause:
    try:
        data = await llm.structured(SYSTEM_PROMPT, _prompt(failure, events, rules), SCHEMA)
    except llm.LLMUnavailable as e:
        return _replay_or_rules(failure, rules, str(e))

    rc = validate(failure, data, rules)
    if rc.source != "rules":
        _cache[sig] = (time.time(), rc)
        llm_memory.remember("diagnosis", signature_key(failure),
                            {k: v for k, v in data.items() if k in SCHEMA["properties"]
                             or k in ("_provider", "_model")})
    return rc


def _replay_or_rules(failure: DetectedFailure, rules: RootCause, why: str) -> RootCause:
    """No live LLM: replay the saved LLM answer for this failure signature, else use the rules."""
    saved = llm_memory.recall("diagnosis", signature_key(failure))
    if saved:
        rc = validate(failure, saved, rules)
        if rc.source != "rules":
            return rc.model_copy(update={"replayed": True,
                                         "fallback_reason": f"Live LLM unavailable ({why}) — "
                                                            f"replayed the saved {rc.source} answer"})
    return _from_rules(rules, why)


def validate(failure: DetectedFailure, data: dict, rules: RootCause) -> RootCause:
    """Check the model's answer before anyone acts on it."""
    hop, action = data.get("failing_hop"), data.get("suggested_action")
    if hop not in SERVICES or action not in ACTIONS:
        return _from_rules(rules, f"invalid LLM answer (hop={hop!r}, action={action!r})")

    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0))))
    except (TypeError, ValueError):
        confidence = 0.0

    # A slow stage is still running: retrying or rerouting it could do the work twice.
    # For delays only "expedite" (see it through) or "escalate" are acceptable answers.
    if failure.failure_type == FailureType.DELAY and action not in (
            ResolutionAction.EXPEDITE.value, ResolutionAction.ESCALATE.value):
        data = {**data, "reasoning": str(data.get("reasoning", "")).strip()
                + f" [Sentinel does not {action} a stage that is still running: it expedites "
                  f"instead.]"}
        action = ResolutionAction.EXPEDITE.value

    # A 4xx (other than login or rate limit) means the service refused the request
    # itself: sending it again unchanged cannot work, so nothing is retried.
    code = failure.error_code or 0
    if failure.failure_type == FailureType.API_ERROR and 400 <= code < 500             and code not in (401, 403, 429) and action in (
                ResolutionAction.RETRY.value, ResolutionAction.REROUTE.value):
        data = {**data, "reasoning": str(data.get("reasoning", "")).strip()
                + f" [HTTP {code} means the request itself was refused; repeating it cannot "
                  f"help, so Sentinel asks a person instead of retrying.]"}
        action = ResolutionAction.ESCALATE.value

    # Older answers (and cautious models) say "escalate" for cases Sentinel's playbook now
    # handles like a human agent; use the playbook action when the AI is sure of the cause
    if action == ResolutionAction.ESCALATE.value and rules.suggested_action in PLAYBOOK \
            and confidence >= MIN_CONFIDENCE:
        action = rules.suggested_action.value
        data = {**data, "reasoning": str(data.get("reasoning", "")).strip()
                + f" [Handled by Sentinel's playbook: {action}, without waiting for a person.]"}

    provider = data.get("_provider", "claude")
    reasoning = str(data.get("reasoning", "")).strip()
    if confidence < MIN_CONFIDENCE and action != ResolutionAction.ESCALATE.value:
        reasoning += f" [Confidence {confidence:.0%} is below {MIN_CONFIDENCE:.0%}: " \
                     f"downgraded '{action}' to escalate.]"
        action = ResolutionAction.ESCALATE.value

    return RootCause(
        order_id=failure.order_id,
        failing_hop=hop,
        cause=str(data.get("cause", "")).strip() or rules.cause,
        evidence=str(data.get("evidence", "")).strip() or rules.evidence,
        confidence=confidence,
        suggested_action=ResolutionAction(action),
        source=provider,
        reasoning=reasoning or None,
        rule_action=rules.suggested_action,
    )
