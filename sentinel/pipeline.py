# sentinel/pipeline.py
# What Sentinel does with each piece of telemetry and each failure:
#
#   telemetry ─▶ detect ─▶ diagnose (LLM / rules) ─▶ policy ─▶ recover ─▶ feedback
#                  ▲                                            │
#   stage watcher ─┘ (stuck stages, predicted SLA breaches)     └▶ SQLite + audit trail

import asyncio
import time
from typing import List

from sentinel import notify, storage
from sentinel.analysis import llm_root_cause
from sentinel.detection.failure_detector import detector
from sentinel.detection.stage_watcher import watcher
from sentinel.feedback.feedback_store import feedback_store
from sentinel.resolution.autonomy import OUTAGE_ORDERS
from sentinel.resolution.policy_engine import policy_engine
from sentinel.resolution.resolution_engine import resolution_engine
from sentinel.state import state
from sentinel.telemetry.collector import collector
from sentinel.telemetry.models import DetectedFailure, FailureType, OrderEvent

WATCH_INTERVAL_S = 0.25


def _guard_key(failure: DetectedFailure) -> tuple:
    """
    Each distinct failure is handled once. Recovery re-calls services, which
    emit fresh telemetry; if the fault is still there it reports the same
    failure again, and acting on it would start a retry loop. SLA delays
    cascade upstream, so only the first delay per order is handled.
    """
    if failure.failure_type == FailureType.DELAY:
        return (failure.order_id, "*", FailureType.DELAY.value)
    return (failure.order_id, failure.service, failure.failure_type.value)


# Failures being handled in the background. Sentinel answers each telemetry event
# as soon as it is recorded and checked, so a slow diagnosis or a retry never holds
# up the service that reported it (a monitor must not slow the pipeline it watches).
_background: set = set()


def handling() -> int:
    """Failures detected whose handling has not started yet (for the in-flight count)."""
    return sum(1 for t in _background if not t.done())


async def ingest(event: OrderEvent, wait: bool = False):
    """Record one telemetry event, learn from it, and handle any failure it reveals.
    The failure is handled in the background unless `wait` is set."""
    collector.record(event)
    watcher.observe_event(event)

    cache = state.order_data.setdefault(event.order_id, {"order_id": event.order_id})
    for k in ("customer_id", "product_id", "quantity", "address"):
        if getattr(event, k):
            cache[k] = getattr(event, k)
    if event.event == "order_initiated":
        state.metrics["total_orders"] += 1
        if event.amount is not None:
            cache["order_value"] = event.amount

    order_events = collector.get_order_events(event.order_id)
    failure, by = detector.inspect(event, order_events), "detector"
    if failure is None:
        failure, by = watcher.check_handoff(event, order_events), "stage_watcher"
    if failure:
        if wait:
            await handle_failure(failure, order_events, detected_by=by)
            return
        task = asyncio.create_task(handle_failure(failure, list(order_events), detected_by=by))
        _background.add(task)
        task.add_done_callback(_background.discard)


async def handle_failure(failure: DetectedFailure, order_events: List[OrderEvent],
                         detected_by: str = "detector"):
    """Diagnose, check policy, recover or escalate, and record one failure."""
    key = _guard_key(failure)
    if key in state.handled:
        return None
    # Mark BEFORE any await, so telemetry produced by the recovery itself
    # can't trigger a second, concurrent resolution
    state.mark_handled(key)

    state.metrics["total_failures"] += 1
    failure_record = failure.model_dump()
    failure_record["recovered"] = None          # unknown until the resolution finishes
    state.push(state.failures, failure_record, state.RECENT_LIMIT)
    # Visible while it is being handled, so a live walkthrough can show each step
    incident = {"failure": failure_record, "root_cause": None, "policy": None,
                "resolution": None, "detected_by": detected_by, "operator": None}
    state.in_flight.setdefault(failure.order_id, []).append(incident)
    storage.audit(detected_by, "failure_detected", failure.order_id,
                  service=failure.service, failure_type=failure.failure_type.value,
                  error_code=failure.error_code, message=failure.error_msg)

    # Diagnose — an LLM reads the order's event timeline; rules if unavailable
    t_diag = time.time()
    rc = await llm_root_cause.analyse(failure, order_events)
    incident["diagnosis_s"] = round(time.time() - t_diag, 3)
    state.push(state.root_causes, rc.model_dump(), state.RECENT_LIMIT)
    incident["root_cause"] = rc.model_dump()
    storage.audit(rc.source, "diagnosed", failure.order_id,
                  failing_hop=rc.failing_hop, cause=rc.cause, confidence=rc.confidence,
                  suggested_action=rc.suggested_action.value,
                  rule_action=rc.rule_action.value if rc.rule_action else None,
                  fallback_reason=rc.fallback_reason)

    # Policy decision (recorded for the audit trail), then recover
    policy = policy_engine.check(failure.failure_type, failure.service, rc.suggested_action)
    storage.audit("policy_engine", "policy_checked", failure.order_id,
                  action=rc.suggested_action.value, auto_allowed=policy["auto_allowed"],
                  policy_id=policy["policy_id"], reason=policy["policy_reason"])
    incident["policy"] = {"action": rc.suggested_action.value, "auto_allowed": policy["auto_allowed"],
                          "level": policy.get("level", "auto"),
                          "reason": policy["policy_reason"], "policy_id": policy["policy_id"]}
    learned = policy["auto_allowed"] and feedback_store.demoted(
        failure.service, failure.failure_type, failure.error_code, rc.suggested_action)
    if learned:              # the learning loop overrides the static policy (see feedback_store)
        incident["policy"].update(auto_allowed=False, level="ask", reason=learned["reason"],
                                  policy_id="learned")
        storage.audit("feedback_loop", "auto_fix_stopped", failure.order_id,
                      action=rc.suggested_action.value, reason=learned["reason"],
                      failures=learned["failures"], orders=learned["orders"])
    _page_on_outage(failure)

    order_data = state.order_data.get(failure.order_id, {"order_id": failure.order_id})
    resolution = await resolution_engine.resolve(failure, rc, order_data)
    state.push(state.resolutions, resolution.model_dump(), state.RECENT_LIMIT)
    failure_record["recovered"] = resolution.success
    storage.audit("sentinel", "auto_recovered" if resolution.success else
                  ("approval_requested" if resolution.level == "ask" else "recovery_failed"),
                  failure.order_id, action=resolution.action.value, result=resolution.result,
                  level=resolution.level)

    incident["resolution"] = resolution.model_dump()
    incident["id"] = storage.save_incident(incident)
    state.push(state.incidents, incident, state.INCIDENT_LIMIT)
    pending = state.in_flight.get(failure.order_id, [])
    if incident in pending:
        pending.remove(incident)
    if not pending:
        state.in_flight.pop(failure.order_id, None)

    feedback_store.record(order_id=failure.order_id, action=resolution.action.value,
                          result=resolution.result or "", failure_type=failure.failure_type.value,
                          success=resolution.success)
    state.metrics["auto_resolved" if resolution.success else "escalated"] += 1

    icon = "🔧" if resolution.success else "🚨"
    print(f"  {icon} [{failure.failure_type.value.upper()}] Order {failure.order_id} @ "
          f"{failure.service} → {resolution.action.value} ({resolution.result}) "
          f"[diagnosed by {rc.source}, detected by {detected_by}]")
    return incident


def _page_on_outage(failure: DetectedFailure, window_s: float = 300):
    """Many orders hitting the same failure is an outage: tell the on-call engineer once."""
    cutoff = time.time() - window_s
    same = {f["order_id"] for f in state.failures
            if f.get("service") == failure.service
            and f.get("failure_type") == failure.failure_type.value
            and (f.get("detected_at") or 0) >= cutoff}
    if len(same) == OUTAGE_ORDERS:
        notify.inform("on_call", failure.order_id,
                      f"Possible outage in {failure.service}",
                      f"{len(same)} orders hit '{failure.error_msg}' at {failure.service} in the "
                      f"last {window_s / 60:.0f} minutes. Sentinel is handling each order and "
                      f"updating customers; please check the service.")


async def watch_loop():
    """Background task: catch stages that are stuck or slow while they still run."""
    while True:
        try:
            await asyncio.sleep(WATCH_INTERVAL_S)
            orders = {oid: collector.get_order_events(oid)
                      for oid in collector.get_active_orders(window_seconds=120)}
            before = len(watcher.warnings)
            for breach in watcher.scan(orders):
                asyncio.create_task(handle_failure(
                    breach, collector.get_order_events(breach.order_id), detected_by="stage_watcher"))
            for w in watcher.warnings[before:]:
                storage.audit("stage_watcher", "sla_breach_predicted", w["order_id"],
                              service=w["service"], elapsed_s=w["elapsed_s"],
                              lead_time_s=w["lead_time_s"], message=w["message"])
        except asyncio.CancelledError:
            raise
        except Exception as e:                    # never let the watcher die
            print(f"  [watcher] error: {e}")


def restore_from_storage():
    """Rebuild the in-memory views from SQLite so history survives restarts."""
    for inc in storage.load_incidents():
        state.incidents.append(inc)
        state.failures.append(inc["failure"])
        state.root_causes.append(inc["root_cause"])
        state.resolutions.append(inc["resolution"])
        res = inc["resolution"]
        state.metrics["total_failures"] += 1
        state.metrics["auto_resolved" if res.get("success") else "escalated"] += 1
        f = inc["failure"]
        feedback_store.record(order_id=f["order_id"], action=res["action"],
                              result=res.get("result") or "", failure_type=f["failure_type"],
                              success=bool(res.get("success")))
    for lst in (state.failures, state.root_causes, state.resolutions):
        del lst[:-state.RECENT_LIMIT]
    if state.incidents:
        print(f"  [storage] restored {len(state.incidents)} incidents from {storage.DB_PATH}")


def reset_all():
    """Forget all incidents, events and learning (the audit trail is kept)."""
    state.clear()
    collector._events.clear()
    collector._all_events.clear()
    feedback_store.clear()
    watcher.reset()
    storage.clear_incidents()
    notify.clear()
    llm_root_cause.forget_recent()


def delete_order(order_id: str) -> int:
    """Remove one order everywhere; returns how many failures were removed."""
    collector._events.pop(order_id, None)
    collector._all_events = [e for e in collector._all_events if e.order_id != order_id]
    removed = state.drop_order(order_id)
    storage.delete_order(order_id)
    return removed
