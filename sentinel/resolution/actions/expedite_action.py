# sentinel/resolution/actions/expedite_action.py
# A stage is running past its SLA. What a shift lead would do: tell the
# customer before they wonder, tell the operations lead, page the on-call
# engineer if many orders are slow at once, and watch the order through.

import asyncio
import time

from sentinel import notify
from sentinel.resolution.autonomy import INFORM, OUTAGE_ORDERS
from sentinel.state import state
from sentinel.telemetry.collector import collector
from sentinel.telemetry.models import DetectedFailure, FailureType, Resolution, ResolutionAction

STAGE_NAME = {"oms": "order confirmation", "inventory": "stock check", "payment": "payment",
              "provisioning": "activation", "notification": "confirmation message"}
WATCH_S = 30.0


def _slow_orders(service: str, window_s: float = 300) -> int:
    cutoff = time.time() - window_s
    return len({f["order_id"] for f in state.failures
                if f.get("failure_type") == FailureType.DELAY.value
                and f.get("service") == service and (f.get("detected_at") or 0) >= cutoff})


def _progressed(order_id: str, service: str, since: float) -> bool:
    for e in collector.get_order_events(order_id):
        if e.timestamp >= since and e.service == service and e.event != "stage_started" \
                and not e.error:
            return True
    return False


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    oid, svc = failure.order_id, failure.service
    stage = STAGE_NAME.get(svc, svc)
    ids = [await notify.tell_customer(
               oid, f"Your order {oid} is taking a little longer than usual at the {stage} step. "
                    f"We are on it and will confirm as soon as it is done. No action is needed "
                    f"from you.", order_data),
           notify.inform("ops_lead", oid, f"Slow {stage}: Sentinel is handling it",
                         f"Order {oid}: {failure.error_msg}. The customer has been updated and "
                         f"Sentinel is watching the order through.")]
    slow = _slow_orders(svc)
    if slow >= OUTAGE_ORDERS:
        ids.append(notify.inform("on_call", oid, f"Possible slowdown in {svc}",
                                 f"{slow} orders hit a slow {stage} in the last 5 minutes. "
                                 f"Customers are being updated; please check {svc}."))

    since = (failure.onset_ts or failure.detected_at) - 1
    deadline = time.time() + WATCH_S
    while time.time() < deadline:
        if _progressed(oid, svc, since):
            return Resolution(order_id=oid, action=ResolutionAction.EXPEDITE,
                              description=(f"{failure.error_msg}\n"
                                           f"  Customer updated before they had to ask; "
                                           f"operations lead informed; the {stage} finished and "
                                           f"the order moved on."),
                              auto_applied=True, success=True, level=INFORM,
                              result=f"{stage} completed after the delay", notifications=ids)
        await asyncio.sleep(0.5)

    ids.append(notify.inform("ops_lead", oid, f"Order still stuck at {stage}",
                             f"Order {oid} has not moved for {WATCH_S:.0f} s after the SLA "
                             f"breach. The customer knows it is delayed. Please investigate {svc}."))
    return Resolution(order_id=oid, action=ResolutionAction.EXPEDITE,
                      description=(f"{failure.error_msg}\n  Customer updated; the order is still "
                                   f"stuck, so the operations lead was told to investigate."),
                      auto_applied=True, success=False, level=INFORM,
                      result=f"still stuck at {stage}; ops lead informed", notifications=ids)
