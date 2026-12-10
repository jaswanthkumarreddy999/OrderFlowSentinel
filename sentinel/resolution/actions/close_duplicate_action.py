# sentinel/resolution/actions/close_duplicate_action.py
# Order management rejected an order as a duplicate. What an order-desk agent
# would do: find the earlier identical order; if it is there, keep it, close the
# copy (it was never charged) and tell the customer. If no earlier order can be
# found, the rejection may be wrong, so ask the order desk before resubmitting.

import time

from sentinel import notify
from sentinel.config import SERVICE_URLS
from sentinel.incidents import close_waiting
from sentinel.resolution.actions.retry_action import call_with_backoff, get_idempotency_key
from sentinel.resolution.autonomy import ASK, DUPLICATE_WINDOW_S, INFORM
from sentinel.state import state
from sentinel.telemetry.collector import collector
from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction


# Only an order that order management accepted and passed on is a real original
ACCEPTED_BY = {"inventory", "payment", "provisioning", "notification"}


def earlier_twin(order_id: str, order_data: dict):
    """The most recent order with the same customer and product placed BEFORE this one."""
    mine = collector.get_order_events(order_id)
    before = mine[0].timestamp if mine else time.time()
    best = None
    for oid, d in state.order_data.items():
        if oid == order_id or d.get("customer_id") != order_data.get("customer_id") \
                or d.get("product_id") != order_data.get("product_id"):
            continue
        ev = collector.get_order_events(oid)
        if not ev or ev[0].timestamp >= before or before - ev[0].timestamp > DUPLICATE_WINDOW_S:
            continue
        if any(e.event == "order_rejected" and "uplicate" in (e.reason or "") for e in ev):
            continue                                 # itself a rejected copy
        if not any(e.service in ACCEPTED_BY for e in ev):
            continue                                 # not accepted (yet): may be a copy too
        if best is None or ev[0].timestamp > best[1]:
            best = (oid, ev[0].timestamp)
    return best[0] if best else None


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    oid = failure.order_id
    twin = earlier_twin(oid, order_data)
    if twin:
        ids = [await notify.tell_customer(
                   oid, f"It looks like you placed the same order twice. We kept your first "
                        f"order {twin} and cancelled the copy {oid}. You were charged only once. "
                        f"No action is needed from you.", order_data),
               notify.inform(
                   "order_desk", oid, "Duplicate order closed by Sentinel",
                   f"Order {oid} was an identical copy of {twin} from the same customer. Kept "
                   f"{twin}, closed {oid} (never charged), and told the customer.")]
        return Resolution(order_id=oid, action=ResolutionAction.CLOSE_DUPLICATE,
                          description=(f"Duplicate submission: {failure.error_msg}\n"
                                       f"  Found the earlier identical order {twin}; kept it and "
                                       f"closed this copy (never charged). Customer and order "
                                       f"desk informed."),
                          auto_applied=True, success=True, level=INFORM,
                          result=f"kept {twin}, closed the copy", notifications=ids)

    async def resubmit():
        ok, _, err = await call_with_backoff(
            f"{SERVICE_URLS['oms']}/order", order_data, get_idempotency_key(oid, "oms"), oid,
            max_attempts=1, extra_headers={"X-Duplicate-Override": "approved"})
        close_waiting(oid, ok, "resubmitted" if ok else f"resubmit failed: {err}",
                      "order desk approved a resubmit")
        return "resubmitted" if ok else f"resubmit failed: {err}"

    async def keep_cancelled():
        await notify.tell_customer(
            oid, f"Your order {oid} matched one you placed earlier, so we did not process it "
                 f"twice. Nothing was charged. Reply ORDER if you did want a second one.",
            order_data)
        close_waiting(oid, False, "kept cancelled; customer told", "kept cancelled")
        return "kept cancelled; customer told"

    ids = [notify.ask(
        "order_desk", oid, "Resubmit an order flagged as a duplicate?",
        what_happened=(f"Order management rejected {oid} as a duplicate, but Sentinel cannot "
                       f"find an earlier identical order from this customer."),
        recommendation="resubmit: without an earlier copy, it is probably a genuine order",
        yes=("resubmit it as a new order", resubmit),
        no=("keep it cancelled and tell the customer", keep_cancelled),
        default="NO",
        group=("duplicate", "order_desk"),
        group_title="Resubmit {n} orders flagged as duplicates?",
        group_what_happened=("Order management rejected these orders as duplicates, but Sentinel "
                             "cannot find an earlier identical order for any of them."),
        detail=f"customer {(order_data or {}).get('customer_id', 'unknown')}")]
    return Resolution(order_id=oid, action=ResolutionAction.CLOSE_DUPLICATE,
                      description=(f"Duplicate submission: {failure.error_msg}\n"
                                   f"  No earlier identical order found, so the order desk was "
                                   f"asked YES/NO. No answer in time → kept cancelled."),
                      auto_applied=True, success=False, level=ASK,
                      result="waiting for the order desk (YES/NO)", notifications=ids)
