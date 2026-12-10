# sentinel/api/routes/operator.py — actions taken by people.
# Every action here requires the header  X-Operator-Key: <operator key>
# (SENTINEL_OPERATOR_KEY, or the key Sentinel generated in data/operator_key).

import secrets
import time
from typing import Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from sentinel import notify, storage
from sentinel.config import operator_key
from sentinel.feedback.feedback_store import feedback_store
from sentinel.pipeline import delete_order as _delete_order, reset_all
from sentinel.resolution.actions import (
    alternate_source_action, enrich_action, reroute_action, reschedule_action,
    retry_action, token_refresh_action,
)
from sentinel.state import state
from sentinel.telemetry.models import DetectedFailure, ResolutionAction

router = APIRouter(tags=["operator"])

_ACTIONS = {
    ResolutionAction.RETRY.value:            retry_action,
    ResolutionAction.REROUTE.value:          reroute_action,
    ResolutionAction.ENRICH_RESUBMIT.value:  enrich_action,
    ResolutionAction.TOKEN_REFRESH.value:    token_refresh_action,
    ResolutionAction.ALTERNATE_SOURCE.value: alternate_source_action,
    ResolutionAction.RESCHEDULE.value:       reschedule_action,
}


def require_operator(key: Optional[str]):
    if not key or not secrets.compare_digest(key.encode(), operator_key().encode()):
        raise HTTPException(status_code=401, detail="Operator key required (X-Operator-Key header)")


class Decision(BaseModel):
    decision: str                 # "approve" | "resolve" | "reject"
    operator: str = "operator"
    note: str = ""


@router.post("/operator/incidents/{incident_id}/decision")
async def operator_decision(incident_id: int, body: Decision,
                            x_operator_key: Optional[str] = Header(None)):
    """
    Human-in-the-loop decision on an escalated incident.
      approve — run the suggested fix now (a retry, if the suggestion was "escalate")
      resolve — the operator fixed it outside Sentinel
      reject  — cancel the order
    Every decision is written to the audit trail and the feedback store.
    """
    require_operator(x_operator_key)
    inc = next((i for i in state.incidents if i.get("id") == incident_id), None)
    if inc is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    if body.decision not in ("approve", "resolve", "reject"):
        raise HTTPException(status_code=400, detail="decision must be approve, resolve or reject")
    if inc.get("operator"):
        raise HTTPException(status_code=409, detail="A decision was already recorded for this incident")

    f, rc = inc["failure"], inc["root_cause"]
    outcome, success = body.decision, body.decision != "reject"
    if body.decision == "approve":
        failure = DetectedFailure(**{k: v for k, v in f.items() if k in DetectedFailure.model_fields})
        module = _ACTIONS.get(rc.get("suggested_action"), retry_action)
        order_data = state.order_data.get(f["order_id"], {"order_id": f["order_id"]})
        res = await module.execute(failure, order_data)
        success, outcome = res.success, res.result or res.description[:80]

    inc["operator"] = {"decision": body.decision, "by": body.operator, "note": body.note,
                       "at": time.time(), "outcome": outcome, "success": success}
    storage.update_incident(incident_id, inc)
    storage.audit(f"operator:{body.operator}", f"operator_{body.decision}", f["order_id"],
                  incident_id=incident_id, note=body.note, outcome=outcome, success=success)
    feedback_store.record(order_id=f["order_id"], action=f"operator_{body.decision}",
                          result=str(outcome), failure_type=f["failure_type"],
                          success=bool(success) and body.decision != "reject")
    return {"incident_id": incident_id, "operator": inc["operator"]}


class Answer(BaseModel):
    answer: str                   # "YES" | "NO"
    by: str = "operator"


@router.get("/notifications")
async def notifications(audience: Optional[str] = None, limit: int = 200):
    """The notification centre: what Sentinel told people, and the questions it asked."""
    rows = notify.listing(audience, limit)
    waiting = sum(1 for n in notify.recent if n.get("status") == "waiting")
    return {"roles": notify.ROLES, "waiting": waiting, "notifications": rows}


@router.post("/notifications/{nid}/answer")
async def answer_notification(nid: int, body: Answer, x_operator_key: Optional[str] = Header(None)):
    """Answer one of Sentinel's YES/NO questions; Sentinel then does what that answer means."""
    require_operator(x_operator_key)
    try:
        return await notify.answer(nid, body.answer, by=body.by)
    except KeyError:
        raise HTTPException(status_code=404, detail="No such question")
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/reset")
async def reset(x_operator_key: Optional[str] = Header(None)):
    """Clear incidents, events and metrics (the audit trail is kept, and records the reset)."""
    require_operator(x_operator_key)
    reset_all()
    storage.audit("operator", "reset_all_data")
    return {"status": "reset", "message": "All data cleared"}


@router.post("/delete-order")
async def delete_order(payload: dict, x_operator_key: Optional[str] = Header(None)):
    """Remove a single order and all its associated data."""
    require_operator(x_operator_key)
    order_id = payload.get("order_id")
    if not order_id:
        return {"error": "order_id required"}
    removed = _delete_order(order_id)
    storage.audit("operator", "order_deleted", order_id)
    return {"deleted": order_id, "failures_removed": removed}
