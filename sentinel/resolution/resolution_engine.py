# sentinel/resolution/resolution_engine.py
# Picks the action, checks the policy, runs it — and keeps people informed like
# a good operations manager: routine fixes just happen; fixes that touch stock,
# appointments or money are reported to the owner; anything Sentinel cannot
# finish becomes one clear YES/NO question.

from sentinel import notify
from sentinel.resolution.actions import (
    alternate_source_action, close_duplicate_action,
    credit_review_action, enrich_action, escalate_action, expedite_action,
    rebook_delivery_action, reroute_action, reschedule_action, retry_action,
    token_refresh_action,
)
from sentinel.feedback.feedback_store import feedback_store
from sentinel.resolution.autonomy import AUTO, INFORM
from sentinel.resolution.policy_engine import policy_engine
from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction, RootCause

A = ResolutionAction
SIMPLE = {A.RETRY: retry_action, A.ENRICH_RESUBMIT: enrich_action,
          A.TOKEN_REFRESH: token_refresh_action, A.REROUTE: reroute_action,
          A.ALTERNATE_SOURCE: alternate_source_action, A.RESCHEDULE: reschedule_action,
          A.CREDIT_REVIEW: credit_review_action, A.CLOSE_DUPLICATE: close_duplicate_action,
          A.EXPEDITE: expedite_action,
          # Refund only as a last resort: both try to rebook the delivery first
          A.REBOOK_DELIVERY: rebook_delivery_action, A.CANCEL_REFUND: rebook_delivery_action}

# Fixes that work but change something an owner cares about: tell them afterwards
INFORM_ON_SUCCESS = {
    A.ALTERNATE_SOURCE: ("warehouse", "Order sourced from another warehouse"),
    A.RESCHEDULE: ("field_ops", "Installation rebooked by Sentinel"),
}


class ResolutionEngine:

    async def resolve(self, failure: DetectedFailure, root_cause: RootCause,
                      order_data: dict) -> Resolution:
        action = root_cause.suggested_action
        policy = policy_engine.check(failure.failure_type, failure.service, action)

        if not policy["auto_allowed"]:
            return await escalate_action.execute(failure, root_cause, order_data,
                                                 why=policy["policy_reason"])

        sig = (failure.service, failure.failure_type, failure.error_code, action)
        learned = feedback_store.demoted(*sig)
        if learned:          # this fix keeps failing for this error right now: ask instead
            return await escalate_action.execute(failure, root_cause, order_data,
                                                 why=learned["reason"])

        module = SIMPLE.get(action)
        if module is None:
            return await escalate_action.execute(failure, root_cause, order_data,
                                                 why="no automatic fix exists for it")
        res = await module.execute(failure, order_data)
        stopped = feedback_store.record_attempt(*sig, res.success, failure.order_id)
        if stopped:
            tell_ops_lead(stopped, failure)

        if res.success and action in INFORM_ON_SUCCESS and res.level == AUTO:
            role, title = INFORM_ON_SUCCESS[action]
            res.notifications.append(notify.inform(
                role, failure.order_id, title,
                f"Order {failure.order_id}: {res.description.splitlines()[0]} "
                f"Done: {res.result}. No action needed."))
            res.level = INFORM

        # A routine fix that did not work (e.g. retries exhausted): ask the owner
        if not res.success and res.level == AUTO:
            asked = await escalate_action.execute(
                failure, root_cause, order_data, why=f"{action.value} did not work ({res.result})")
            asked.description = res.description + "\n\n" + asked.description
            return asked
        return res


def tell_ops_lead(stopped: dict, failure: DetectedFailure):
    """Once, when Sentinel learns a fix has stopped working: tell the operations lead."""
    from sentinel.feedback.feedback_store import LEARN_WINDOW_S
    notify.inform(
        "ops_lead", failure.order_id,
        f"Sentinel stopped automatic {stopped['action']} at {failure.service}",
        f"{stopped['action'].replace('_', ' ').capitalize()} failed for orders "
        f"{', '.join(stopped['orders'])} with the same error ({failure.error_msg}). Sentinel has "
        f"learned it is not working right now, so the next orders with this error go straight "
        f"to the on-call engineer as one YES/NO question instead of waiting on retries. It runs "
        f"the fix automatically again as soon as an approved try succeeds, or after "
        f"{LEARN_WINDOW_S // 60} minutes. Please check {failure.service}.")


# Singleton
resolution_engine = ResolutionEngine()
