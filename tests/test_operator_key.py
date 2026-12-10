# tests/test_operator_key.py
# Every operator action needs the operator key; a key is generated when none is set.
import pytest
from fastapi import HTTPException

from sentinel import config
from sentinel.api.routes import operator


def test_key_always_required(monkeypatch):
    monkeypatch.setattr(operator, "operator_key", lambda: "s3cret")
    for bad in (None, "", "wrong"):
        with pytest.raises(HTTPException) as e:
            operator.require_operator(bad)
        assert e.value.status_code == 401
    operator.require_operator("s3cret")      # the right key passes


def test_key_generated_once_and_kept(monkeypatch, tmp_path):
    monkeypatch.delenv("SENTINEL_OPERATOR_KEY", raising=False)
    monkeypatch.setattr(config, "OPERATOR_KEY_FILE", tmp_path / "operator_key")
    monkeypatch.setattr(config, "_operator_key", None)
    first = config.operator_key()
    assert len(first) >= 12 and (tmp_path / "operator_key").read_text().strip() == first
    monkeypatch.setattr(config, "_operator_key", None)          # a restart
    assert config.operator_key() == first


def test_environment_key_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("SENTINEL_OPERATOR_KEY", "from-env")
    monkeypatch.setattr(config, "OPERATOR_KEY_FILE", tmp_path / "operator_key")
    monkeypatch.setattr(config, "_operator_key", None)
    assert config.operator_key() == "from-env"
    assert not (tmp_path / "operator_key").exists()


def test_only_the_dashboard_may_call_from_a_browser():
    from fastapi.testclient import TestClient
    from sentinel.api.app import app
    c = TestClient(app)
    ok = c.options("/reset", headers={"Origin": "http://localhost:3000",
                                       "Access-Control-Request-Method": "POST"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    bad = c.options("/reset", headers={"Origin": "https://evil.example",
                                        "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in bad.headers
