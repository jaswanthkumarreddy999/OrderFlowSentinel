# tests/test_operator_key.py
# The operator key is optional: off by default for local use, enforced when set.
import pytest
from fastapi import HTTPException

from sentinel.api.routes import operator


def test_no_key_needed_when_none_is_configured(monkeypatch):
    monkeypatch.setattr(operator, "OPERATOR_KEY", "")
    operator.require_operator(None)          # no exception


def test_key_enforced_when_configured(monkeypatch):
    monkeypatch.setattr(operator, "OPERATOR_KEY", "s3cret")
    with pytest.raises(HTTPException) as e:
        operator.require_operator(None)
    assert e.value.status_code == 401
    with pytest.raises(HTTPException):
        operator.require_operator("wrong")
    operator.require_operator("s3cret")      # the right key passes
