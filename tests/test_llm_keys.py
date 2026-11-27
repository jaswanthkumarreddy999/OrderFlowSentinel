# tests/test_llm_keys.py
# Gemini key/model rotation and live key changes — fake HTTP layer, no network.
import sys, os, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from sentinel import llm


class FakeGemini(llm.GeminiProvider):
    """GeminiProvider with scripted keys and per-(key, model) behaviour."""
    def __init__(self, keys, behaviour, models=("m1", "m2")):
        super().__init__()
        self._keys, self.behaviour, self.calls = list(keys), behaviour, []
        self._models = list(models)

    def keys(self):
        return list(self._keys)

    async def _call_one(self, key, model, system, user, schema, max_tokens):
        self.calls.append((key, model))
        what = self.behaviour.get((key, model), "ok")
        if what == "429":
            raise llm.RateLimited("quota", retry_after=60)
        if what == "reject":
            raise llm._KeyRejected("HTTP 403")
        return {"ok": True}


def run(g):
    saved = llm.GEMINI_MODELS
    llm.GEMINI_MODELS = g._models
    try:
        return asyncio.run(g._call("s", "u", {}, 10))
    finally:
        llm.GEMINI_MODELS = saved


def test_rotates_to_next_model_when_first_is_rate_limited():
    g = FakeGemini(["A"], {("A", "m1"): "429"})
    data = run(g)
    assert data["_model"] == "m2"
    assert g.calls == [("A", "m1"), ("A", "m2")]


def test_rotates_to_next_key_when_all_models_limited():
    g = FakeGemini(["A", "B"], {("A", "m1"): "429", ("A", "m2"): "429"})
    data = run(g)
    assert g.calls[-1] == ("B", "m1") and data["ok"]


def test_cooled_slot_is_skipped_without_a_call():
    g = FakeGemini(["A"], {("A", "m1"): "429"})
    run(g)
    g.calls.clear()
    run(g)
    assert g.calls == [("A", "m2")]          # m1 is cooling down, not retried


def test_rejected_key_is_skipped_and_new_key_works():
    g = FakeGemini(["BAD"], {("BAD", "m1"): "reject"})
    try:
        run(g)
        assert False, "expected LLMUnavailable"
    except llm.LLMUnavailable:
        pass
    assert "rejected" in g.why_unavailable()
    g._keys = ["GOOD"]                        # user saves a new key with setx
    assert g.why_unavailable() is None
    assert run(g)["ok"]


def test_all_slots_limited_reports_shortest_wait():
    g = FakeGemini(["A"], {("A", "m1"): "429", ("A", "m2"): "429"})
    try:
        run(g)
        assert False
    except llm.RateLimited as e:
        assert 50 < e.retry_after <= 60
    llm_models = llm.GEMINI_MODELS
    llm.GEMINI_MODELS = g._models
    try:
        assert g.cooling_down() > 50          # provider skipped until a slot frees up
        g._keys = ["A", "NEW"]                # …unless a new key is added
        assert g.cooling_down() == 0
    finally:
        llm.GEMINI_MODELS = llm_models


def test_key_list_parsing(monkeypatch=None):
    saved = dict(os.environ)
    try:
        os.environ["GEMINI_API_KEYS"] = "k1, k2;k3,k1"
        os.environ["GEMINI_API_KEY"] = "k4"
        orig = llm._user_var
        llm._user_var = lambda name: None     # ignore real registry values in the test
        try:
            assert llm._secret_list("GEMINI_API_KEYS", "GEMINI_API_KEY") == ["k1", "k2", "k3", "k4"]
        finally:
            llm._user_var = orig
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_fingerprint_hides_key():
    fp = llm._fingerprint("super-secret-key")
    assert len(fp) == 6 and "secret" not in fp


def test_daily_quota_waits_until_reset():
    wait = llm._retry_after({}, "Quota exceeded: requests per day")
    assert 0 < wait <= 86400
