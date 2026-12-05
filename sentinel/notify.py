# sentinel/notify.py
# The notification centre: how Sentinel tells people what it did, and asks them
# when it must.
#
#   inform(role, ...)        Sentinel already acted; tell the responsible person.
#   tell_customer(...)       A plain message to the customer (sent through the
#                            notification service, like any SMS/email).
#   ask(role, ...)           Only for very risky decisions. One clear message:
#                            what happened, what Sentinel recommends, "Reply YES
#                            to …", "Reply NO to …", and what happens if nobody
#                            answers by the deadline (always the safe option).
#
# Every notification is stored in SQLite and written to the audit trail. Roles
# stand for the people a real operations team would page; in production each
# role maps to an email address, a Slack channel or an on-call rota.

import asyncio
import os
import time
from typing import Awaitable, Callable, Dict, List, Optional

import httpx

from sentinel import storage
from sentinel.config import SERVICE_URLS

ROLES = {
    "finance":    "Finance team",
    "warehouse":  "Warehouse manager",
    "field_ops":  "Field operations lead",
    "order_desk": "Order desk",
    "ops_lead":   "Operations lead",
    "on_call":    "On-call engineer",
    "customer":   "Customer",
}

# How long a person has to answer an approval before Sentinel takes the safe default
APPROVAL_TIMEOUT_S = float(os.environ.get("SENTINEL_APPROVAL_TIMEOUT_S", "900"))

RECENT_LIMIT = 500
recent: List[dict] = []                       # newest first, for the dashboard
_handlers: Dict[int, Dict[str, Callable[[], Awaitable[str]]]] = {}


def _clock(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def _save(rec: dict) -> dict:
    rec["id"] = storage.save_notification(rec)
    recent.insert(0, rec)
    del recent[RECENT_LIMIT:]
    return rec


def _new(kind: str, audience: str, order_id: Optional[str], title: str, message: str,
         **extra) -> dict:
    return {"ts": time.time(), "kind": kind, "audience": audience,
            "audience_label": ROLES.get(audience, audience), "order_id": order_id,
            "title": title, "message": message, **extra}


def inform(role: str, order_id: Optional[str], title: str, message: str) -> int:
    """Sentinel has already acted: let the responsible person know."""
    rec = _save(_new("info", role, order_id, title, message))
    storage.audit("sentinel", "informed", order_id, audience=role, title=title,
                  notification_id=rec["id"])
    return rec["id"]


async def tell_customer(order_id: str, message: str, order_data: Optional[dict] = None) -> int:
    """Send the customer a plain message through the notification service."""
    od = order_data or {}
    payload = {"order_id": order_id, "customer_id": od.get("customer_id", "unknown"),
               "product_id": od.get("product_id", "unknown"),
               "quantity": int(od.get("quantity") or 1),
               "address": od.get("address", ""), "message": message}
    delivered = False
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.post(f"{SERVICE_URLS['notification']}/send", json=payload,
                                  headers={"X-Resubmit": "customer-update"})
            body = r.json() if r.content else {}
            delivered = r.status_code < 400 and not (
                isinstance(body, dict) and int(body.get("status_code") or 0) >= 400)
    except Exception:
        delivered = False
    rec = _save(_new("customer", "customer", order_id, "Message to the customer", message,
                     delivered=delivered))
    storage.audit("sentinel", "customer_messaged", order_id, delivered=delivered,
                  message=message, notification_id=rec["id"])
    return rec["id"]


def ask(role: str, order_id: Optional[str], title: str, what_happened: str,
        recommendation: str, yes: tuple, no: tuple, default: str = "NO",
        timeout_s: Optional[float] = None) -> int:
    """
    Ask one person one clear question. `yes` and `no` are (what it does, handler):
    the handler is an async function run when that answer arrives and returns a
    short result. If nobody answers in time, `default` ("YES" or "NO") is applied;
    it should always be the safe choice.
    """
    deadline = time.time() + (APPROVAL_TIMEOUT_S if timeout_s is None else timeout_s)
    choices = {"YES": yes[0], "NO": no[0]}
    message = (f"What happened: {what_happened}\n"
               f"Sentinel recommends: {recommendation}\n"
               f"Reply YES to {yes[0]}.\n"
               f"Reply NO to {no[0]}.\n"
               f"No answer by {_clock(deadline)}? Sentinel will {choices[default]}.")
    rec = _save(_new("approval", role, order_id, title, message, status="waiting",
                     choices=choices, default=default, deadline=deadline,
                     recommendation=recommendation))
    _handlers[rec["id"]] = {"YES": yes[1], "NO": no[1]}
    storage.audit("sentinel", "approval_requested", order_id, audience=role, title=title,
                  notification_id=rec["id"], default=default)
    return rec["id"]


def get(nid: int) -> Optional[dict]:
    return next((n for n in recent if n["id"] == nid), None)


async def answer(nid: int, choice: str, by: str = "operator") -> dict:
    """Apply a YES/NO answer: run what that answer means and record the outcome."""
    rec = get(nid)
    if rec is None or rec.get("kind") != "approval":
        raise KeyError("No such approval")
    if rec.get("status") != "waiting":
        raise ValueError(f"Already {rec.get('status')}")
    choice = choice.strip().upper()
    if choice not in ("YES", "NO"):
        raise ValueError("Answer YES or NO")
    rec["status"] = "running"
    handler = _handlers.pop(nid, {}).get(choice)
    try:
        outcome = await handler() if handler else "nothing to do (Sentinel restarted)"
    except Exception as e:                       # report, never crash the caller
        outcome = f"failed: {type(e).__name__}: {e}"
    rec.update(status="answered" if by != "timeout" else "defaulted", answer=choice,
               answered_by=by, answered_at=time.time(), outcome=outcome)
    storage.update_notification(nid, rec)
    storage.audit(by if by == "timeout" else f"operator:{by}", "approval_answered",
                  rec.get("order_id"), notification_id=nid, answer=choice, outcome=outcome)
    return rec


async def expire_due():
    """Apply the safe default to every approval whose deadline has passed."""
    now = time.time()
    for rec in list(recent):
        if rec.get("kind") == "approval" and rec.get("status") == "waiting" \
                and rec.get("deadline", now + 1) <= now:
            try:
                await answer(rec["id"], rec.get("default", "NO"), by="timeout")
            except (KeyError, ValueError):
                pass


async def expiry_loop(interval_s: float = 5.0):
    while True:
        await asyncio.sleep(interval_s)
        try:
            await expire_due()
        except Exception as e:                   # never let the loop die
            print(f"  [notify] error: {e}")


def listing(audience: Optional[str] = None, limit: int = 200) -> List[dict]:
    rows = [n for n in recent if audience in (None, "", n["audience"])]
    return rows[:limit]


def restore():
    """Reload recent notifications; approvals waiting from before a restart can no
    longer run their action, so they are closed and say so."""
    recent.clear()
    for rec in storage.load_notifications(RECENT_LIMIT):
        if rec.get("kind") == "approval" and rec.get("status") == "waiting":
            rec.update(status="closed", outcome="Sentinel restarted before an answer arrived")
            storage.update_notification(rec["id"], rec)
        recent.append(rec)


def clear():
    recent.clear()
    _handlers.clear()
    storage.clear_notifications()
