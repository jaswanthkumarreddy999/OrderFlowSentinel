# sentinel/resolution/actions/credit_review_action.py
# Payment declined: over the credit limit. What a credit manager would do:
#   a small overage for a customer in good standing → approve it, complete the
#   order, and tell Finance afterwards;
#   a large overage → ask Finance one clear YES/NO question, and meanwhile tell
#   the customer their payment is being confirmed. No answer → decline safely.

import re

from sentinel import notify
from sentinel.incidents import close_waiting
from sentinel.config import SERVICE_URLS
from sentinel.resolution.actions.retry_action import call_with_backoff, get_idempotency_key
from sentinel.resolution.autonomy import ASK, INFORM, credit_level
from sentinel.state import state
from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction


def _amounts(msg: str):
    nums = [float(n) for n in re.findall(r"\$?([\d,]+\.\d{2})", msg or "")]
    return (nums[0], nums[1]) if len(nums) >= 2 else (None, None)


def _good_history(customer_id: str, order_id: str) -> int:
    """Earlier orders of this customer Sentinel saw without trouble."""
    troubled = {i["failure"]["order_id"] for i in state.incidents}
    return sum(1 for oid, d in state.order_data.items()
               if d.get("customer_id") == customer_id and oid != order_id and oid not in troubled)


async def _charge_with_override(failure, order_data, amount) -> bool:
    ok, _, _ = await call_with_backoff(
        f"{SERVICE_URLS['payment']}/charge", order_data,
        get_idempotency_key(failure.order_id, "payment"), failure.order_id, max_attempts=2,
        extra_headers={"X-Credit-Override": f"{amount:.2f}"})
    return ok


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    total, limit = _amounts(failure.error_msg)
    oid, cust = failure.order_id, order_data.get("customer_id", "the customer")
    if total is None:
        total, limit = 0.0, 0.0
    level, why = credit_level(total, limit)
    history = _good_history(cust, oid)
    ids = []

    if level == INFORM:
        ok = await _charge_with_override(failure, order_data, total)
        if ok:
            ids.append(notify.inform(
                "finance", oid, "Credit overage approved by Sentinel",
                f"Order {oid} for {cust}: ${total:.2f} against a ${limit:.2f} limit. "
                f"Approved because {why}; {history} earlier orders were fine. "
                f"The order is complete. No action needed unless you disagree."))
            return Resolution(order_id=oid, action=ResolutionAction.CREDIT_REVIEW,
                              description=(f"Over the credit limit: {failure.error_msg}\n"
                                           f"  Approved the overage ({why}) and completed the "
                                           f"order. Finance was informed."),
                              auto_applied=True, success=True, level=INFORM,
                              result=f"overage approved, ${total:.2f}", notifications=ids)
        level, why = ASK, "the approved charge did not go through"

    async def approve():
        if await _charge_with_override(failure, order_data, total):
            close_waiting(oid, True, "approved by Finance", "Finance approved; order completed")
            return "charged and completed"
        close_waiting(oid, False, "approved, but the charge failed", "charge failed after approval")
        return "the charge failed"

    async def decline():
        await notify.tell_customer(
            oid, f"We couldn't complete payment of ${total:.2f} for order {oid}: it is above your "
                 f"credit limit. Nothing has been charged. Reply PAY to get a link to pay another "
                 f"way, or CANCEL to cancel the order.", order_data)
        close_waiting(oid, False, "declined; customer offered another way to pay",
                      "declined; customer told")
        return "declined; customer told"

    ids.append(notify.ask(
        "finance", oid, f"Approve a credit overage of ${total - limit:.2f}?",
        what_happened=(f"Order {oid} from {cust} costs ${total:.2f}, but the credit limit is "
                       f"${limit:.2f}. Sentinel did not approve it because {why}."),
        recommendation=("approve: the customer has a clean order history"
                        if history else "decline: no earlier order history to rely on"),
        yes=("approve the charge and complete the order", approve),
        no=("decline it and tell the customer how to pay another way", decline),
        default="NO",
        # Several overages waiting at once become one list for Finance, every order's
        # amount shown, split by whether Sentinel recommends approving them
        group=("credit_overage", "finance", bool(history)),
        group_title=("Approve credit overages for {n} orders ({total} in all)?" if history
                     else "Approve credit overages for {n} orders without order history ({total} in all)?"),
        group_what_happened=("These orders are above their customers' credit limits. Sentinel did "
                             "not approve them alone because each is over the automatic limit "
                             "or the customer has no earlier orders."),
        detail=f"{cust}, ${total:.2f} against a ${limit:.2f} limit (${total - limit:.2f} over)",
        amount=total))
    ids.append(await notify.tell_customer(
        oid, f"Thanks for your order {oid}. We are confirming your payment and will update you "
             f"shortly. No action is needed from you.", order_data))
    return Resolution(order_id=oid, action=ResolutionAction.CREDIT_REVIEW,
                      description=(f"Over the credit limit: {failure.error_msg}\n"
                                   f"  Too risky to approve alone ({why}). Finance was asked a "
                                   f"YES/NO question; the customer was told the payment is being "
                                   f"confirmed. No answer in time → declined safely."),
                      auto_applied=True, success=False, level=ASK,
                      result="waiting for Finance (YES/NO)", notifications=ids)
