# sentinel/resolution/actions/cancel_refund_action.py
# The order cannot be delivered (no courier before the promised date). What an
# operations manager would do: undo the order cleanly, in reverse — refund the
# payment, put the stock back, cancel the order — and tell the customer at once.
#
# Up to the automatic refund limit Sentinel does it and informs Finance and the
# warehouse. Above it, Finance gets one YES/NO question; meanwhile the customer
# is told the delivery is delayed. No answer → the order stays on hold (no money
# moves without approval). Every call is idempotent, so nothing happens twice.

import asyncio

import httpx

from sentinel import notify
from sentinel.config import SERVICE_URLS
from sentinel.incidents import close_waiting
from sentinel.resolution.autonomy import ASK, INFORM, refund_level
from sentinel.telemetry.collector import collector
from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction


async def _charged(order_id: str) -> float:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            led = (await client.get(f"{SERVICE_URLS['payment']}/ledger")).json()
        return sum(c["amount"] for c in led.get("charges", []) if c["order_id"] == order_id)
    except Exception:
        return 0.0


async def _warehouse_url(order_id: str) -> str:
    """The inventory instance that reserved the stock (its event may still be on its way)."""
    for _ in range(10):
        for e in collector.get_order_events(order_id):
            if e.event == "stock_reserved":
                fallback = (e.extra or {}).get("instance") == "fallback"
                return SERVICE_URLS["inventory_fallback" if fallback else "inventory"]
        await asyncio.sleep(0.3)
    return SERVICE_URLS["inventory"]


async def _undo(order_id: str, order_data: dict, why: str) -> list:
    """Refund → release stock → cancel. Returns what was done, step by step."""
    steps = []
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = (await client.post(f"{SERVICE_URLS['payment']}/refund",
                               json={"order_id": order_id, "reason": why})).json()
        steps.append(f"refunded ${r['amount']:.2f}" if r.get("status") == "ok"
                     else f"no refund needed ({r.get('reason', 'nothing charged')})")
        url = await _warehouse_url(order_id)
        r = (await client.post(f"{url}/release", json={
            "order_id": order_id, "product_id": order_data.get("product_id", ""),
            "quantity": int(order_data.get("quantity") or 1)})).json()
        steps.append(f"stock released at the {r.get('warehouse', 'warehouse')}")
        r = (await client.post(f"{SERVICE_URLS['oms']}/cancel",
                               json={"order_id": order_id, "reason": why})).json()
        steps.append("order cancelled" if r.get("status") == "ok" else "cancel failed")
    return steps


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    oid = failure.order_id
    amount = await _charged(oid)
    level, why = refund_level(amount)
    reason = failure.error_msg or "the order cannot be delivered"

    async def undo_and_tell() -> str:
        steps = await _undo(oid, order_data, reason)
        await notify.tell_customer(
            oid, f"We're sorry: no courier can deliver order {oid} in the coming days. We have "
                 f"cancelled it and refunded ${amount:.2f}; it will reach your account in 3–5 "
                 f"working days. No action is needed from you.", order_data)
        notify.inform("warehouse", oid, "Stock released after a cancelled delivery",
                      f"Order {oid}: {'; '.join(steps)}.")
        return "; ".join(steps)

    if level == INFORM:
        done = await undo_and_tell()
        ids = [notify.inform("finance", oid, "Refund issued by Sentinel",
                             f"Order {oid} could not be delivered ({reason}). Sentinel refunded "
                             f"${amount:.2f} because {why}. Steps: {done}.")]
        return Resolution(order_id=oid, action=ResolutionAction.CANCEL_REFUND,
                          description=(f"Cannot deliver: {reason}\n"
                                       f"  Undone in reverse: {done}. Customer told; Finance and "
                                       f"the warehouse informed."),
                          auto_applied=True, success=True, level=INFORM,
                          result=f"cancelled and refunded ${amount:.2f}", notifications=ids)

    async def approve():
        done = await undo_and_tell()
        close_waiting(oid, True, f"refunded ${amount:.2f} after approval", done)
        return done

    async def hold():
        notify.inform("ops_lead", oid, "Undeliverable order kept on hold",
                      f"Finance did not approve refunding ${amount:.2f} for order {oid}. It stays "
                      f"on hold; please arrange delivery or a decision with the customer.")
        close_waiting(oid, False, "on hold; operations lead informed", "kept on hold")
        return "kept on hold; operations lead informed"

    ids = [notify.ask(
        "finance", oid, f"Refund ${amount:.2f} for an order we cannot deliver?",
        what_happened=f"Order {oid} cannot be delivered: {reason}. The customer has paid ${amount:.2f}.",
        recommendation="approve: the order cannot be delivered on time, and a quick refund keeps the customer",
        yes=("refund the customer, release the stock and cancel the order", approve),
        no=("keep the order on hold and hand it to the operations lead", hold),
        default="NO",
        group=("refund", "finance"),
        group_title="Refund {n} orders we cannot deliver ({total} in all)?",
        group_what_happened=("These orders cannot be delivered and their customers have paid. "
                             "Each refund is above the automatic limit."),
        detail=f"${amount:.2f}, {reason}", amount=amount),
        await notify.tell_customer(
            oid, f"Your order {oid} is delayed: we are arranging delivery and will update you "
                 f"shortly. No action is needed from you.", order_data)]
    return Resolution(order_id=oid, action=ResolutionAction.CANCEL_REFUND,
                      description=(f"Cannot deliver: {reason}\n"
                                   f"  The refund (${amount:.2f}) is above the automatic limit "
                                   f"({why}), so Finance was asked YES/NO; the customer was told "
                                   f"it is delayed. No answer in time → kept on hold."),
                      auto_applied=True, success=False, level=ASK,
                      result="waiting for Finance (YES/NO)", notifications=ids)
