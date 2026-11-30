# tests/test_idempotency.py
# The payment service must charge once per Idempotency-Key, and Sentinel's
# retries must carry the same key the pipeline used on the original call.
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
from fastapi.testclient import TestClient

from simulator.config import idempotency_key
from simulator.services import payment_service
from sentinel.resolution.actions.retry_action import get_idempotency_key

ORDER = {"order_id": "T-IDEM-1", "customer_id": "CUST_001",
         "product_id": "PROD_001", "quantity": 1, "address": "12 MG Road, Mumbai 400001"}


@pytest.fixture
def client(monkeypatch):
    # Keep telemetry away from any running Sentinel; the provisioning call
    # fails fast or is swallowed, which does not affect the charge itself.
    from simulator.services import common
    async def _noop(event):
        return None
    monkeypatch.setattr(common, "emit_event", _noop)
    monkeypatch.setattr(payment_service, "emit_event", _noop)
    monkeypatch.setitem(payment_service.SERVICE_URLS, "provisioning", "http://127.0.0.1:9")
    payment_service._clear_ledger()
    payment_service.fault.set({"type": None})
    payment_service.truth.entries.clear()
    with TestClient(payment_service.app) as c:
        yield c
    payment_service.fault.set({"type": None})
    payment_service._clear_ledger()


def _ledger(client):
    return client.get("/ledger").json()


def test_sentinel_retry_uses_the_pipelines_key():
    assert get_idempotency_key("O1", "payment") == idempotency_key("O1", "payment")
    assert get_idempotency_key("O1", "payment") == get_idempotency_key("O1", "payment")
    assert get_idempotency_key("O1", "payment") != get_idempotency_key("O2", "payment")


def test_lost_response_retry_does_not_charge_twice(client):
    client.post("/fault", json={"type": "lost_response"})
    headers = {"Idempotency-Key": idempotency_key(ORDER["order_id"], "payment")}

    first = client.post("/charge", json=ORDER, headers=headers).json()
    assert first["status_code"] == 504          # charged, but the caller sees a failure

    retry = client.post("/charge", json=ORDER,
                        headers={**headers, "X-Retry-Attempt": "1"}).json()
    assert retry["status"] == "ok"
    assert retry["idempotent_replay"] is True

    ledger = _ledger(client)
    assert ledger["charges_per_order"] == {ORDER["order_id"]: 1}
    assert ledger["duplicate_charged_orders"] == []


def test_without_a_key_the_retry_would_double_charge(client):
    # The hazard the key prevents: same scenario, no key → charged twice.
    client.post("/fault", json={"type": "lost_response"})
    client.post("/charge", json=ORDER)
    client.post("/charge", json=ORDER)
    assert _ledger(client)["duplicate_charged_orders"] == [ORDER["order_id"]]


def test_failed_charge_is_not_remembered(client):
    # A 504 BEFORE charging moved no money, so the retry must really charge.
    client.post("/fault", json={"type": "504"})
    headers = {"Idempotency-Key": idempotency_key(ORDER["order_id"], "payment")}
    assert client.post("/charge", json=ORDER, headers=headers).json()["status_code"] == 504
    assert _ledger(client)["charges"] == []

    client.post("/fault", json={"type": None})
    ok = client.post("/charge", json=ORDER, headers=headers).json()
    assert ok["status"] == "ok" and ok["idempotent_replay"] is False
    assert _ledger(client)["charges_per_order"] == {ORDER["order_id"]: 1}


def test_truth_clear_also_clears_ledger(client):
    client.post("/charge", json=ORDER)
    client.post("/truth/clear")
    assert _ledger(client)["charges"] == []
