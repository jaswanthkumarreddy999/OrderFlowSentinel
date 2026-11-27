# tests/test_watcher_clusters_storage.py
import sys, os, tempfile, importlib
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from sentinel.telemetry.models import OrderEvent, FailureType
from sentinel.detection.stage_watcher import StageWatcher, StageBaseline
from sentinel.analysis.clustering import cluster


def ev(service, event, t, **kw):
    return OrderEvent(order_id="O1", service=service, event=event, timestamp=t, **kw)


# ── baselines ────────────────────────────────────────────────────────────────

def test_baseline_learns_from_healthy_runs_only():
    b = StageBaseline("payment")                 # SLA 8 s
    for x in [0.10, 0.12, 0.11, 0.09, 0.10, 0.11]:
        b.observe(x)
    b.observe(13.0)                              # an outage must not be learned
    assert b.n == 6
    assert 0.09 < b.mean < 0.12
    assert 1.0 <= b.warn_threshold() <= 0.6 * 8


def test_baseline_defaults_to_half_sla_until_learned():
    assert StageBaseline("oms").warn_threshold() == 2.5      # OMS SLA 5 s


# ── in-flight detection ──────────────────────────────────────────────────────

def test_in_flight_stage_is_the_one_still_working():
    events = [ev("oms", "stage_started", 0), ev("inventory", "stage_started", 0.2),
              ev("payment", "stage_started", 0.4)]
    assert StageWatcher.in_flight(events) == ("payment", 0.4)


def test_completed_order_has_nothing_in_flight():
    events = [ev("payment", "stage_started", 0), ev("payment", "payment_charged", 0.3)]
    assert StageWatcher.in_flight(events) is None


def test_stuck_stage_breach_detected_while_in_flight():
    w = StageWatcher()
    events = {"O1": [ev("oms", "stage_started", 100.0)]}       # OMS never hands off
    assert w.scan(events, now=103.0) == []                      # 3 s: warning only
    assert len(w.warnings) == 1 and w.warnings[0]["lead_time_s"] == 2.0
    breaches = w.scan(events, now=105.2)                        # past the 5 s SLA
    assert len(breaches) == 1
    b = breaches[0]
    assert b.failure_type == FailureType.DELAY and b.service == "oms"
    assert b.onset_ts == 105.0                                  # the moment the SLA was crossed
    assert w.scan(events, now=106.0) == []                      # reported once


def test_learned_baseline_warns_much_earlier():
    w = StageWatcher()
    for _ in range(10):
        w.observe_event(OrderEvent(order_id="x", service="payment", event="payment_charged",
                                   timestamp=1.0, elapsed_seconds=0.1))
    events = {"O1": [ev("payment", "stage_started", 100.0)]}
    w.scan(events, now=101.5)                                   # 1.5 s ≫ 0.1 s normal
    assert len(w.warnings) == 1
    assert w.warnings[0]["lead_time_s"] > 6                     # 6.5 s before the 8 s SLA


# ── clustering ───────────────────────────────────────────────────────────────

def fail(order, t, code=504, service="payment", recovered=True):
    return {"order_id": order, "service": service, "failure_type": "api_error",
            "error_code": code, "error_msg": f"HTTP {code} after {t}s", "detected_at": t,
            "recovered": recovered}


def test_same_failure_across_orders_is_one_incident():
    clusters = cluster([fail(f"O{i}", 100 + i) for i in range(6)], now=110)
    assert len(clusters) == 1
    c = clusters[0]
    assert c["order_count"] == 6 and c["active"] and c["recovered"] == 6


def test_different_failures_are_separate_incidents():
    clusters = cluster([fail("A", 100), fail("B", 101, code=429, service="inventory")], now=105)
    assert len(clusters) == 2


def test_unrecovered_outage_is_critical():
    clusters = cluster([fail(f"O{i}", 100 + i, recovered=False) for i in range(5)], now=106)
    assert clusters[0]["severity"] == "critical"


def test_old_incident_is_not_active():
    assert cluster([fail("A", 100)], now=1000)[0]["active"] is False


# ── storage ──────────────────────────────────────────────────────────────────

def test_storage_round_trip_and_audit():
    with tempfile.TemporaryDirectory() as d:
        os.environ["SENTINEL_DB"] = os.path.join(d, "t.db")
        from sentinel import storage
        storage = importlib.reload(storage)
        rec = {"failure": {"order_id": "O1", "service": "payment", "failure_type": "api_error",
                           "detected_at": 1.0},
               "root_cause": {}, "resolution": {"success": False}, "operator": None}
        iid = storage.save_incident(rec)
        rec["operator"] = {"decision": "resolve"}
        storage.update_incident(iid, rec)
        loaded = storage.load_incidents()
        assert loaded[0]["id"] == iid and loaded[0]["operator"]["decision"] == "resolve"

        storage.audit("operator:asha", "operator_resolve", "O1", note="fixed by phone")
        storage.audit("policy_engine", "policy_checked", "O2", action="retry", auto_allowed=True)
        entry = storage.get_audit(order_id="O1")[0]
        assert entry["actor"] == "operator:asha" and entry["detail"]["note"] == "fixed by phone"

        storage.clear_incidents()
        assert storage.load_incidents() == []
        assert storage.get_audit(order_id="O2")[0]["detail"]["action"] == "retry"
        assert storage.stats()["audit_entries"] == 2          # audit survives a reset
        storage._conn.close()
        storage._conn = None
    del os.environ["SENTINEL_DB"]
    importlib.reload(storage)
