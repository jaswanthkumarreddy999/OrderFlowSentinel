# tests/test_under_load.py
# What keeps detection exact when thousands of orders arrive at once: trace context
# on hand-offs, waiting out telemetry lag, events kept in time order, batched
# telemetry, and one SLA delay per order in the scoring.
import time

from fastapi.testclient import TestClient

from evaluation.scoring import first_attempt_truths
from sentinel.detection.stage_watcher import StageWatcher
from sentinel.telemetry.collector import TelemetryCollector
from sentinel.telemetry.models import FailureType, OrderEvent


def _start(service, at, upstream=None, upstream_started=None, order="O1"):
    extra = {"upstream": upstream, "upstream_started": upstream_started} if upstream else None
    return OrderEvent(order_id=order, service=service, event="stage_started",
                      timestamp=at, extra=extra)


def test_a_late_handoff_is_a_breach_of_the_stage_before():
    w, t0 = StageWatcher(), 1000.0
    f = w.check_handoff(_start("inventory", t0 + 6.2, "oms", t0), [])
    assert f is not None and f.failure_type == FailureType.DELAY and f.service == "oms"
    assert f.onset_ts == t0 + 5                              # OMS limit is 5 s
    assert "6.2s" in f.error_msg
    # Reported once only
    assert w.check_handoff(_start("inventory", t0 + 6.3, "oms", t0), []) is None


def test_an_on_time_handoff_or_one_without_trace_context_is_not():
    w, t0 = StageWatcher(), 1000.0
    assert w.check_handoff(_start("inventory", t0 + 4.0, "oms", t0), []) is None
    # A retry Sentinel made itself carries no trace context: nothing to measure,
    # however long ago the earlier stage started
    old = [_start("oms", t0)]
    assert w.check_handoff(_start("inventory", t0 + 60), old) is None


def test_waits_out_telemetry_lag_before_calling_a_stage_stuck():
    w = StageWatcher()
    now = time.time()
    assert w.lag_allowance(now) == 0.0                       # on time: no waiting
    for _ in range(20):                                      # events arriving 3 s late
        w.observe_event(OrderEvent(order_id="X", service="oms", event="order_received",
                                   timestamp=time.time() - 3.0))
    allowance = w.lag_allowance()
    assert 6.0 < allowance <= 15.0
    stuck = {"O1": [_start("oms", now - 6.0)]}              # 6 s in, limit 5 s
    assert w.scan(stuck, now=now) == []                      # could just be late telemetry
    breach = w.scan(stuck, now=now + allowance)
    assert len(breach) == 1 and breach[0].onset_ts == now - 1.0   # onset is not moved


def test_events_are_kept_in_time_order_whatever_order_they_arrive_in():
    c = TelemetryCollector()
    for at in (3.0, 1.0, 2.0, 5.0, 4.0):
        c.record(OrderEvent(order_id="O1", service="oms", event="x", timestamp=at))
    assert [e.timestamp for e in c.get_order_events("O1")] == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_batched_telemetry_is_accepted(monkeypatch):
    from fastapi import FastAPI
    from sentinel.api.routes import telemetry
    got = []

    async def fake_ingest(event, wait=False):
        got.append(event.event)
    monkeypatch.setattr(telemetry, "ingest", fake_ingest)
    app = FastAPI()
    app.include_router(telemetry.router)
    client = TestClient(app)
    r = client.post("/telemetry/events", json={"events": [
        {"order_id": "O1", "service": "oms", "event": "stage_started", "timestamp": 1.0},
        {"order_id": "O1", "service": "oms", "event": "order_received", "timestamp": 1.1}]})
    assert r.status_code == 200 and r.json()["events"] == 2
    assert got == ["stage_started", "order_received"]


def test_only_the_first_slow_stage_of_an_order_is_scored():
    truth = [
        {"order_id": "O1", "service": "oms", "kind": "delay", "onset": 5.0, "reason": "",
         "code": None, "recovery_attempt": False, "injected": False},
        {"order_id": "O1", "service": "provisioning", "kind": "delay", "onset": 20.0, "reason": "",
         "code": None, "recovery_attempt": False, "injected": False},
        {"order_id": "O1", "service": "payment", "kind": "api_error", "onset": 9.0, "reason": "",
         "code": 504, "recovery_attempt": False, "injected": True},
    ]
    assert set(first_attempt_truths(truth)) == {("O1", "oms", "delay"), ("O1", "payment", "api_error")}
