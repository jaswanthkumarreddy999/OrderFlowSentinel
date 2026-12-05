# sentinel/incidents.py
# Finishing an incident later: when a person answers an approval (or the safe
# default is applied at the deadline), the incident that was waiting is updated
# with what finally happened.

from sentinel import storage
from sentinel.state import state


def close_waiting(order_id: str, success: bool, result: str, note: str = "") -> bool:
    """Update the latest incident of this order that is waiting for an answer."""
    for inc in reversed(state.incidents):
        res = inc.get("resolution") or {}
        if inc["failure"]["order_id"] == order_id and res.get("level") == "ask" \
                and str(res.get("result", "")).startswith("waiting"):
            res["success"] = success
            res["result"] = result
            if note:
                res["description"] = (res.get("description") or "") + f"\n  Outcome: {note}"
            inc["failure"]["recovered"] = success
            if success:
                state.metrics["escalated"] = max(0, state.metrics["escalated"] - 1)
                state.metrics["auto_resolved"] += 1
            if inc.get("id"):
                storage.update_incident(inc["id"], inc)
            return True
    return False
