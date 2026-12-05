# sentinel/resolution/policy_engine.py
# Policy-Controlled Recovery — governs WHICH actions Sentinel is allowed
# to take automatically and WHICH must go to a human operator.
#
# This implements USP 02 from the PPT:
#   "Flexible consent framework and secure data recovery options.
#    Ensures data privacy and compliance."

from sentinel.telemetry.models import FailureType, ResolutionAction


# ── Policy Definitions ─────────────────────────────────────────────────────────
#
# Each policy entry defines:
#   failure_type   : which category of failure this applies to
#   service        : which service (or "*" for any)
#   action         : what action is being governed
#   auto_allowed   : True = Sentinel can act automatically
#                    False = must escalate to human operator
#   max_retries    : maximum automatic retry attempts allowed
#   reason         : human-readable justification for this policy
#
# DESIGN PRINCIPLE:
#   - Reversible, low-risk actions (retry, reroute) → auto-allowed
#   - Irreversible or financial actions (charge, refund) → human required
#   - Data-modifying actions (address change) → auto-allowed only for
#     known-safe transformations (normalisation)

POLICIES = [
    # ── API Errors ──────────────────────────────────────────────────────────
    {
        "failure_type": FailureType.API_ERROR,
        "service":      "payment",
        "action":       ResolutionAction.RETRY,
        "level":        "auto",
        "auto_allowed": True,
        "max_retries":  3,
        "reason": (
            "Transient payment failures (504/500) are safe to retry using "
            "idempotency keys — no duplicate charges can occur."
        ),
    },
    {
        "failure_type": FailureType.API_ERROR,
        "service":      "inventory",
        "action":       ResolutionAction.REROUTE,
        "level":        "auto",
        "auto_allowed": True,
        "max_retries":  2,
        "reason": (
            "Rate-limited inventory requests can be safely rerouted or "
            "retried after a cooldown window."
        ),
    },
    {
        "failure_type": FailureType.API_ERROR,
        "service":      "*",
        "action":       ResolutionAction.RETRY,
        "level":        "auto",
        "auto_allowed": True,
        "max_retries":  3,
        "reason": (
            "Generic transient API errors are safe to retry with back-off. "
            "Idempotency keys prevent duplicate side effects."
        ),
    },
    {
        "failure_type": FailureType.API_ERROR,
        "service":      "*",
        "action":       ResolutionAction.TOKEN_REFRESH,
        "level":        "auto",
        "auto_allowed": True,
        "max_retries":  1,
        "reason": "Auth token refresh is a safe, non-destructive operation.",
    },

    # ── Rejections ───────────────────────────────────────────────────────────
    {
        "failure_type": FailureType.REJECTION,
        "service":      "provisioning",
        "action":       ResolutionAction.ENRICH_RESUBMIT,
        "level":        "auto",
        "auto_allowed": True,
        "max_retries":  1,
        "reason": (
            "Address normalisation is a deterministic, non-destructive "
            "transformation. Resubmission is safe as the order has not "
            "yet been charged."
        ),
    },
    {
        "failure_type": FailureType.REJECTION,
        "service":      "inventory",
        "action":       ResolutionAction.ALTERNATE_SOURCE,
        "level":        "inform",
        "auto_allowed": True,
        "max_retries":  1,
        "reason": (
            "Reserving the item at another warehouse is reversible and happens "
            "before payment, so nothing is charged twice. If no warehouse has "
            "stock, the order goes to a human."
        ),
    },
    {
        "failure_type": FailureType.REJECTION,
        "service":      "provisioning",
        "action":       ResolutionAction.RESCHEDULE,
        "level":        "inform",
        "auto_allowed": True,
        "max_retries":  1,
        "reason": (
            "Moving an installation to the next slot with a free engineer is "
            "routine if it is within 48 hours, and the customer is told the new "
            "time. Later dates need the customer's agreement, so they escalate."
        ),
    },
    {
        "failure_type": FailureType.REJECTION,
        "service":      "payment",
        "action":       ResolutionAction.ESCALATE,
        "level":        "ask",
        "auto_allowed": False,
        "max_retries":  0,
        "reason": (
            "Credit limit violations involve financial decisions. "
            "Policy requires human approval before any override."
        ),
    },
    {
        "failure_type": FailureType.REJECTION,
        "service":      "inventory",
        "action":       ResolutionAction.ESCALATE,
        "level":        "ask",
        "auto_allowed": False,
        "max_retries":  0,
        "reason": (
            "When no warehouse has the item, the next step is a business "
            "decision — backorder, substitution or cancellation — so a human makes it."
        ),
    },
    {
        "failure_type": FailureType.REJECTION,
        "service":      "oms",
        "action":       ResolutionAction.ESCALATE,
        "level":        "ask",
        "auto_allowed": False,
        "max_retries":  0,
        "reason": (
            "Duplicate order detection requires human verification to "
            "prevent accidental cancellation of a valid order."
        ),
    },

    # ── Delays ───────────────────────────────────────────────────────────────
    {
        "failure_type": FailureType.DELAY,
        "service":      "*",
        "action":       ResolutionAction.ESCALATE,
        "level":        "ask",
        "auto_allowed": False,
        "max_retries":  0,
        "reason": (
            "SLA delays may indicate systemic issues. Policy requires "
            "operator awareness before any corrective action."
        ),
    },
    # ── Act like a human operator, then inform (asks only above a risk limit) ──
    {
        "failure_type": FailureType.REJECTION,
        "service":      "payment",
        "action":       ResolutionAction.CREDIT_REVIEW,
        "level":        "inform",
        "auto_allowed": True,
        "max_retries":  1,
        "reason": (
            "A credit manager approves a small overage for a good customer and tells "
            "Finance afterwards. Above the allowed overage, Finance gets a YES/NO question."
        ),
    },
    {
        "failure_type": FailureType.REJECTION,
        "service":      "oms",
        "action":       ResolutionAction.CLOSE_DUPLICATE,
        "level":        "inform",
        "auto_allowed": True,
        "max_retries":  0,
        "reason": (
            "If the earlier identical order exists, keep it and close the copy (it was never "
            "charged), then tell the customer. Without an earlier order, ask the order desk."
        ),
    },
    {
        "failure_type": FailureType.DELAY,
        "service":      "*",
        "action":       ResolutionAction.EXPEDITE,
        "level":        "inform",
        "auto_allowed": True,
        "max_retries":  0,
        "reason": (
            "Tell the customer before they wonder, inform the operations lead, page on-call "
            "if many orders are slow, and watch the order through."
        ),
    },
    {
        "failure_type": FailureType.REJECTION,
        "service":      "provisioning",
        "action":       ResolutionAction.REBOOK_DELIVERY,
        "level":        "inform",
        "auto_allowed": True,
        "max_retries":  1,
        "reason": (
            "Keep the sale: book the next courier pickup within 3 days, tell the customer the "
            "new date and inform field operations. Refund only if nothing can deliver it."
        ),
    },
    {
        "failure_type": FailureType.REJECTION,
        "service":      "provisioning",
        "action":       ResolutionAction.CANCEL_REFUND,
        "level":        "inform",
        "auto_allowed": True,
        "max_retries":  0,
        "reason": (
            "An order that cannot be delivered is undone in reverse (refund, release stock, "
            "cancel) and the customer told. Refunds above the automatic limit need Finance's YES."
        ),
    },
]


class PolicyEngine:
    """
    Checks whether a proposed resolution action is permitted by policy.
    Implements the consent/compliance framework described in the PPT.
    """

    def check(
        self,
        failure_type: FailureType,
        service: str,
        action: ResolutionAction,
    ) -> dict:
        """
        Returns:
          {
            "allowed":      bool,
            "auto_allowed": bool,
            "max_retries":  int,
            "policy_reason": str,
            "policy_id":     int   (index in POLICIES list)
          }
        """
        # Find the most specific matching policy
        # (service-specific beats wildcard)
        matched = None
        for i, p in enumerate(POLICIES):
            if p["failure_type"] != failure_type and p["failure_type"] != "*":
                continue
            if p["action"] != action:
                continue
            if p["service"] == service:
                # Exact service match — highest priority
                matched = (i, p)
                break
            if p["service"] == "*" and matched is None:
                # Wildcard — use as fallback
                matched = (i, p)

        if matched:
            idx, policy = matched
            return {
                "allowed":       True,
                "auto_allowed":  policy["auto_allowed"],
                "level":         policy.get("level", "auto"),
                "max_retries":   policy["max_retries"],
                "policy_reason": policy["reason"],
                "policy_id":     idx,
            }

        # No policy found → default: escalate for human review
        return {
            "allowed":       True,
            "auto_allowed":  False,
            "level":         "ask",
            "max_retries":   0,
            "policy_reason": (
                "No explicit policy defined for this failure/action combination. "
                "Defaulting to human escalation per compliance requirements."
            ),
            "policy_id":     -1,
        }

    def get_all_policies(self) -> list:
        """Returns all policies — for the dashboard compliance view."""
        return [
            {
                "id":           i,
                "failure_type": p["failure_type"].value,
                "service":      p["service"],
                "action":       p["action"].value,
                "auto_allowed": p["auto_allowed"],
                "level":        p.get("level", "auto"),
                "max_retries":  p["max_retries"],
                "reason":       p["reason"],
            }
            for i, p in enumerate(POLICIES)
        ]


# Singleton
policy_engine = PolicyEngine()
