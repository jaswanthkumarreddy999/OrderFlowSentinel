# tests/test_stress_lab.py
# The dashboard's Stress Test tab: how a wave's faults are chosen and scored,
# and that orders hitting the same failure at once share one AI diagnosis.
import asyncio
import random

from sentinel.analysis import llm_root_cause
from sentinel.telemetry.models import DetectedFailure, FailureType
from simulator.stress_api import StressConfig, FaultPick, plan_wave, wave_orders, wave_stats


def test_random_waves_use_at_most_one_fault_per_service_from_the_pool():
    cfg = StressConfig(mode="random", pool=["payment_504", "payment_500", "inventory_503", "oms_500"],
                       min_faults=2, max_faults=5, min_rate=0.2, max_rate=0.4)
    rng = random.Random(1)
    for _ in range(50):
        faults = plan_wave(cfg, rng)
        services = [f["service"] for f in faults]
        assert len(services) == len(set(services))          # one per service
        assert 2 <= len(faults) <= 3                         # only 3 services in the pool
        assert all(f["id"] in cfg.pool for f in faults)
        assert all(0.2 <= f["rate"] <= 0.4 for f in faults)


def test_picked_faults_keep_one_per_service_and_their_rate():
    cfg = StressConfig(mode="fixed", faults=[FaultPick(id="payment_504", rate=1.0),
                                             FaultPick(id="payment_500", rate=0.3),
                                             FaultPick(id="inventory_503", rate=0.3),
                                             FaultPick(id="not_a_fault", rate=0.5)])
    faults = plan_wave(cfg, random.Random(0))
    assert {(f["id"], f["rate"]) for f in faults} == {("payment_500", 0.3), ("inventory_503", 0.3)}


def test_same_seed_same_run():
    cfg = StressConfig(mode="random", min_faults=1, max_faults=4, wrong_pincode_pct=30)
    a, b = random.Random(42), random.Random(42)
    assert [plan_wave(cfg, a) for _ in range(5)] == [plan_wave(cfg, b) for _ in range(5)]
    assert wave_orders("X", 1, 20, cfg, random.Random(3)) == wave_orders("X", 1, 20, cfg, random.Random(3))


def _incident(oid, *, source="gemini", cached=False, success=True, level="auto", notes=(), diag=0.5):
    return {"failure": {"order_id": oid, "service": "payment", "failure_type": "api_error",
                        "error_code": 504, "detected_at": 100.0},
            "root_cause": {"source": source, "cached": cached, "failing_hop": "payment",
                           "suggested_action": "retry"},
            "policy": {"policy_id": "learned"} if level == "ask" else {"policy_id": "p"},
            "resolution": {"success": success, "level": level, "auto_applied": level != "ask",
                           "timestamp": 102.0, "notifications": list(notes)},
            "diagnosis_s": diag}


def test_wave_stats_counts_ai_calls_reuse_and_one_question_per_outage():
    wave = {"n": 1, "faults": [], "orders": ["A", "B", "C"], "settled": 1}
    incidents = [_incident("A", diag=1.2), _incident("B", cached=True, diag=0.1),
                 _incident("C", cached=True, level="ask", success=False, notes=[7, 8], diag=0.1)]
    truth = [{"order_id": o, "service": "payment", "kind": "api_error", "code": 504,
              "reason": "x", "onset": 99.0, "recovery_attempt": False, "injected": True}
             for o in "ABC"]
    seen = set()
    w = wave_stats(wave, incidents, truth, {"A", "B"}, seen, approvals={7})   # 8: a customer message
    assert (w["failures"], w["caught"], w["completed"]) == (3, 3, 2)
    assert (w["ai_calls"], w["reused"], w["rules"]) == (1, 2, 0)
    assert (w["fixed"], w["asked"], w["new_questions"], w["skipped_retries"]) == (2, 1, 1, 1)
    assert w["diagnosis_ms"] == 467 and w["handle_s"] == 2.0
    # The same question in the next wave is not a new one
    again = wave_stats({**wave, "n": 2}, incidents, truth, {"A", "B"}, seen, approvals={7})
    assert again["new_questions"] == 0


def test_orders_failing_together_share_one_ai_diagnosis(monkeypatch):
    calls = []

    async def fake_structured(system, user, schema, max_tokens=None):
        calls.append(1)
        await asyncio.sleep(0.05)
        return {"failing_hop": "payment", "cause": "Payment gateway timeout", "evidence": "HTTP 504",
                "suggested_action": "retry", "confidence": 0.9, "reasoning": "504 from provider",
                "_provider": "gemini"}

    monkeypatch.setattr(llm_root_cause.llm, "enabled", lambda: True)
    monkeypatch.setattr(llm_root_cause.llm, "structured", fake_structured)
    monkeypatch.setattr(llm_root_cause.llm_memory, "remember", lambda *a, **k: None)
    llm_root_cause.forget_recent()

    def failure(oid):
        return DetectedFailure(order_id=oid, service="payment", failure_type=FailureType.API_ERROR,
                               error_code=504, error_msg="Gateway Timeout")

    async def run():
        return await asyncio.gather(*[llm_root_cause.analyse(failure(f"O{i}"), []) for i in range(8)])

    rcs = asyncio.run(run())
    assert len(calls) == 1                                   # one AI call for eight orders
    assert [rc.order_id for rc in rcs] == [f"O{i}" for i in range(8)]
    assert sum(rc.cached for rc in rcs) == 7
    assert all(rc.suggested_action == rcs[0].suggested_action for rc in rcs)
    llm_root_cause.forget_recent()


def test_every_stress_order_has_its_own_customer_with_a_high_credit_limit():
    from simulator.services.payment_service import CREDIT_LIMITS
    cfg = StressConfig(orders=500, per_wave=50)
    customers = [o["customer_id"] for w in range(1, 11)
                 for o in wave_orders("105233", w, 50, cfg, random.Random(w))]
    assert len(set(customers)) == 500                      # no two look like duplicates
    assert all(CREDIT_LIMITS[c] > 10_000 for c in customers)


def test_a_finished_run_keeps_its_scores_after_sentinel_is_cleared(monkeypatch):
    import asyncio
    from simulator import stress_api

    wave = {"n": 1, "orders": ["LABX-W01-000"], "values": {"LABX-W01-000": 100.0},
            "faults": [], "settled": 1.0}
    live = {"caught": 1}

    def fake_stats(w, *a, **k):
        keys = ("orders", "completed", "failures", "caught", "fixed", "asked", "new_questions",
                "unsafe", "skipped_retries", "ai_calls", "reused", "rules", "orders_at_risk",
                "orders_saved", "value_at_risk", "value_saved", "not_accepted")
        return {k: (live["caught"] if k in ("caught", "failures") else 0) for k in keys}

    class Quiet:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, *a, **k): raise RuntimeError("offline")

    monkeypatch.setattr(stress_api, "wave_stats", fake_stats)
    monkeypatch.setattr(stress_api.httpx, "AsyncClient", Quiet)
    monkeypatch.setattr(stress_api, "_run", {"id": "X", "running": False, "phase": "finished",
                                             "sent": 1, "total": 1, "config": {}, "started": 0,
                                             "finished": 1, "waves": [wave]})
    first = asyncio.run(stress_api.status())
    assert first["totals"]["caught"] == 1 and not first.get("kept")
    live["caught"] = 0                                    # Sentinel's data cleared
    after = asyncio.run(stress_api.status())
    assert after["totals"]["caught"] == 1 and after["kept"] is True
