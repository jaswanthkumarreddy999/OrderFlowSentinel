# sentinel/resolution/resolution_engine.py
# Orchestrates: picks the right action, checks policy, then executes.

from sentinel.telemetry.models import (
    DetectedFailure, RootCause, Resolution,
    FailureType, ResolutionAction
)
from sentinel.resolution.actions import (
    retry_action, enrich_action, escalate_action, reroute_action, token_refresh_action,
    alternate_source_action, reschedule_action,
)
from sentinel.resolution.policy_engine import policy_engine


class ResolutionEngine:

    async def resolve(
        self,
        failure: DetectedFailure,
        root_cause: RootCause,
        order_data: dict
    ) -> Resolution:

        action = root_cause.suggested_action

        # ── 1. Check policy BEFORE acting ──────────────────────────────────
        policy = policy_engine.check(
            failure_type=failure.failure_type,
            service=failure.service,
            action=action,
        )

        # If policy says this action must go to human → escalate immediately
        if not policy["auto_allowed"]:
            res = await escalate_action.execute(failure, root_cause)
            # Append the policy reason to the description so the operator
            # knows WHY it wasn't auto-resolved
            res.description = (
                res.description +
                f"\n\n  Policy: {policy['policy_reason']}"
            )
            return res

        # ── 2. Policy approved — execute the action ─────────────────────────
        if action == ResolutionAction.RETRY:
            return await retry_action.execute(failure, order_data)

        if action == ResolutionAction.ENRICH_RESUBMIT:
            return await enrich_action.execute(failure, order_data)

        if action == ResolutionAction.TOKEN_REFRESH:
            return await token_refresh_action.execute(failure, order_data)

        if action == ResolutionAction.REROUTE:
            return await reroute_action.execute(failure, order_data)

        if action == ResolutionAction.ALTERNATE_SOURCE:
            return await alternate_source_action.execute(failure, order_data)

        if action == ResolutionAction.RESCHEDULE:
            return await reschedule_action.execute(failure, order_data)

        # ── 3. Fallback — escalate anything unhandled ───────────────────────
        return await escalate_action.execute(failure, root_cause)


# Singleton
resolution_engine = ResolutionEngine()
