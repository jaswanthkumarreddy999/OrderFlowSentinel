# sentinel/analysis/root_cause_agent.py
# Maps a detected failure to its probable root cause with a human-readable explanation

from sentinel.telemetry.models import (
    DetectedFailure, RootCause, FailureType, ResolutionAction
)

# Root-cause knowledge base:
# Maps (failure_type, service, error_code_range) → (cause, evidence_template, action)
KNOWLEDGE_BASE = [
    {
        "match": lambda f: f.failure_type == FailureType.API_ERROR and f.error_code == 504,
        "cause": "Downstream gateway timeout — the target service did not respond within the expected window.",
        "evidence": "HTTP 504 from {service}. Likely causes: network partition, backend overload, or gateway misconfiguration.",
        "action": ResolutionAction.RETRY,
        "confidence": 0.90
    },
    {
        "match": lambda f: f.failure_type == FailureType.API_ERROR and f.error_code == 503,
        "cause": "Service temporarily unavailable — the target service is overloaded or down.",
        "evidence": "HTTP 503 from {service}. Backend likely restarting or under high load. Safe to retry after back-off.",
        "action": ResolutionAction.RETRY,
        "confidence": 0.88
    },
    {
        "match": lambda f: (f.failure_type == FailureType.API_ERROR and f.service == "notification"
                            and f.error_code and f.error_code >= 500),
        "cause": "Order confirmation not delivered — the SMS/email service failed after the order was activated.",
        "evidence": "HTTP {error_code} from notification. The order itself succeeded; only the customer message is missing. Resending is safe.",
        "action": ResolutionAction.RETRY,
        "confidence": 0.90
    },
    {
        "match": lambda f: f.failure_type == FailureType.API_ERROR and f.error_code == 500,
        "cause": "Internal server error — the target service threw an unhandled exception.",
        "evidence": "HTTP 500 from {service}. Could be transient (DB spike, memory pressure). Retry advised; escalate if persistent.",
        "action": ResolutionAction.RETRY,
        "confidence": 0.75
    },
    {
        "match": lambda f: f.failure_type == FailureType.API_ERROR and f.error_code == 429,
        "cause": "Rate limit exceeded — too many requests sent to the service in a short window.",
        "evidence": "HTTP 429 from {service}. Must throttle request rate and re-route or wait for quota reset.",
        "action": ResolutionAction.REROUTE,
        "confidence": 0.95
    },
    {
        "match": lambda f: f.failure_type == FailureType.API_ERROR and f.error_code in (401, 403),
        "cause": "Authentication / authorization failure — token expired or insufficient permissions.",
        "evidence": "HTTP {error_code} from {service}. Refresh the auth token and retry.",
        "action": ResolutionAction.TOKEN_REFRESH,
        "confidence": 0.92
    },
    {
        "match": lambda f: (
            f.failure_type == FailureType.REJECTION
            and f.error_msg and "address" in f.error_msg.lower()
        ),
        "cause": "Address validation failure — the shipping address could not be matched to a known format.",
        "evidence": "Rejection from {service}: '{error_msg}'. Address likely missing postcode or contains invalid characters. Fixable by normalisation.",
        "action": ResolutionAction.ENRICH_RESUBMIT,
        "confidence": 0.85
    },
    {
        "match": lambda f: (
            f.failure_type == FailureType.REJECTION
            and f.error_msg and "credit" in f.error_msg.lower()
        ),
        "cause": "Credit limit exceeded — order total exceeds customer's approved credit.",
        "evidence": "Rejection from {service}: '{error_msg}'. A small overage can be approved within policy; a large one needs Finance.",
        "action": ResolutionAction.CREDIT_REVIEW,
        "confidence": 0.90
    },
    {
        "match": lambda f: (
            f.failure_type == FailureType.REJECTION
            and f.error_msg and "engineer" in f.error_msg.lower()
        ),
        "cause": "No field engineer free for the booked installation slot — the order cannot be activated as booked.",
        "evidence": "Rejection from {service}: '{error_msg}'. The order is valid; only the appointment needs to move to a slot with an engineer.",
        "action": ResolutionAction.RESCHEDULE,
        "confidence": 0.90
    },
    {
        "match": lambda f: (
            f.failure_type == FailureType.REJECTION
            and f.error_msg and ("stock" in f.error_msg.lower() or "inventory" in f.error_msg.lower())
        ),
        "cause": "Out of stock at the warehouse that received the order — another warehouse may still have it.",
        "evidence": "Rejection from {service}: '{error_msg}'. Nothing has been charged yet, so the item can be reserved at another warehouse; if none has it, a human decides on backorder or substitute.",
        "action": ResolutionAction.ALTERNATE_SOURCE,
        "confidence": 0.90
    },
    {
        "match": lambda f: (
            f.failure_type == FailureType.REJECTION
            and f.error_msg and "duplicate" in f.error_msg.lower()
        ),
        "cause": "Duplicate order — the customer appears to have submitted the same order twice.",
        "evidence": "Rejection from {service}: '{error_msg}'. Usually a double click or an app retry. If the earlier identical order exists, keep it and close the copy; otherwise ask the order desk.",
        "action": ResolutionAction.CLOSE_DUPLICATE,
        "confidence": 0.88
    },
    {
        "match": lambda f: f.failure_type == FailureType.DELAY,
        "cause": "Processing delay beyond SLA threshold — the stage took longer than the agreed time window.",
        "evidence": "{error_msg}. May indicate queue backlog, resource contention, or a stalled callback. Update the customer, inform the operations lead and see the order through.",
        "action": ResolutionAction.EXPEDITE,
        "confidence": 0.80
    },
    {
        "match": lambda f: (
            f.failure_type == FailureType.REJECTION
            and f.error_msg and "courier" in f.error_msg.lower()
        ),
        "cause": "The order cannot ship on the promised date — no courier can collect it in time.",
        "evidence": "Rejection from {service}: '{error_msg}'. A retry will not create courier capacity; book the next pickup and tell the customer the new date. Refund only if nothing can deliver it within a few days.",
        "action": ResolutionAction.REBOOK_DELIVERY,
        "confidence": 0.88
    },
]

# Fallback
_FALLBACK = {
    "cause": "Unknown failure — no matching rule in knowledge base.",
    "evidence": "Event from {service}: {error_msg}. Manual investigation required.",
    "action": ResolutionAction.ESCALATE,
    "confidence": 0.40
}


class RootCauseAgent:

    def analyse(self, failure: DetectedFailure) -> RootCause:
        fmt = {
            "service":    failure.service,
            "error_msg":  failure.error_msg or "",
            "error_code": failure.error_code or "",
        }

        for rule in KNOWLEDGE_BASE:
            try:
                if rule["match"](failure):
                    return RootCause(
                        order_id=failure.order_id,
                        failing_hop=failure.service,
                        cause=rule["cause"],
                        evidence=rule["evidence"].format(**fmt),
                        confidence=rule["confidence"],
                        suggested_action=rule["action"]
                    )
            except Exception:
                continue

        return RootCause(
            order_id=failure.order_id,
            failing_hop=failure.service,
            cause=_FALLBACK["cause"],
            evidence=_FALLBACK["evidence"].format(**fmt),
            confidence=_FALLBACK["confidence"],
            suggested_action=_FALLBACK["action"]
        )


# Singleton
root_cause_agent = RootCauseAgent()
