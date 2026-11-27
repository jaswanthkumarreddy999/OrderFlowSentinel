# tests/test_llm_providers.py
# Provider chain (Claude → Gemini → rules), with fake providers — no keys or network.
import sys, os, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from sentinel import llm


class FakeProvider(llm._Provider):
    def __init__(self, name, answer=None, error=None, available=True):
        super().__init__()
        self.name, self.label = name, name.title()
        self._answer, self._error, self._available = answer, error, available

    @property
    def model(self):
        return f"{self.name}-model"

    def why_unavailable(self):
        return None if self._available else "no key"

    async def _call(self, system, user, schema, max_tokens):
        if self._error:
            raise llm.LLMUnavailable(self._error)
        return dict(self._answer)


class Chain:
    """Swap in fake providers for the duration of a test."""
    def __init__(self, *providers):
        self.providers = providers

    def __enter__(self):
        self._saved = (llm.PROVIDERS, llm.ORDER, llm.MODE)
        llm.PROVIDERS = {p.name: p for p in self.providers}
        llm.ORDER = [p.name for p in self.providers]
        llm.MODE = "auto"
        return self

    def __exit__(self, *exc):
        llm.PROVIDERS, llm.ORDER, llm.MODE = self._saved


def ask():
    return asyncio.run(llm.structured("sys", "user", {"type": "object"}))


def test_first_provider_answers():
    with Chain(FakeProvider("claude", {"x": 1}), FakeProvider("gemini", {"x": 2})):
        data = ask()
    assert data["x"] == 1 and data["_provider"] == "claude"


def test_falls_over_to_gemini_when_claude_fails():
    claude = FakeProvider("claude", error="RateLimitError")
    with Chain(claude, FakeProvider("gemini", {"x": 2})):
        data = ask()
        st = llm.status()
    assert data["_provider"] == "gemini" and data["_model"] == "gemini-model"
    assert claude.stats["failed"] == 1
    assert st["ok"] == 1 and st["failed"] == 1


def test_skips_unconfigured_provider():
    with Chain(FakeProvider("claude", available=False), FakeProvider("gemini", {"x": 2})):
        st = llm.status()
        data = ask()
    assert st["provider"] == "Gemini" and st["chain"] == ["Gemini"]
    assert data["_provider"] == "gemini"


def test_all_fail_raises_for_rule_fallback():
    with Chain(FakeProvider("claude", error="no credit"), FakeProvider("gemini", error="HTTP 429")):
        try:
            ask()
            assert False, "expected LLMUnavailable"
        except llm.LLMUnavailable as e:
            assert "no credit" in str(e) and "HTTP 429" in str(e)


def test_off_switch():
    with Chain(FakeProvider("gemini", {"x": 2})):
        llm.MODE = "off"
        assert not llm.enabled()
        assert "SENTINEL_LLM=off" in llm.status()["reason"]


def test_gemini_text_from_last_step():
    interaction = {"id": "i1", "steps": [
        {"type": "thought", "content": [{"type": "thought", "summary": "…"}]},
        {"type": "model_output", "content": [{"type": "text", "text": '{"a": '},
                                             {"type": "text", "text": '1}'}]},
    ]}
    assert llm._gemini_text(interaction) == '{"a": 1}'


def test_gemini_text_falls_back_to_output_text():
    assert llm._gemini_text({"output_text": '{"a": 1}'}) == '{"a": 1}'


def test_bad_json_is_unavailable():
    try:
        llm._parse_json("not json", "Gemini")
        assert False
    except llm.LLMUnavailable:
        pass


class RateLimitedProvider(FakeProvider):
    async def _call(self, system, user, schema, max_tokens):
        raise llm.RateLimited("HTTP 429", retry_after=60)


def test_rate_limited_provider_is_skipped_during_cooldown():
    gem = RateLimitedProvider("gemini")
    with Chain(gem):
        try:
            ask()
        except llm.LLMUnavailable:
            pass
        assert gem.cooling_down() > 50
        assert not llm.enabled()                      # skipped → rules, no wasted call
        assert "rate-limited" in llm.unavailable_reason()
        assert llm.status()["provider"] == "Gemini"   # still the configured engine
    assert gem.stats["calls"] == 1 and gem.stats["rate_limited"] == 1


def test_retry_after_parsing():
    assert llm._retry_after({"retry-after": "12"}) == 12.0
    assert llm._retry_after({}, "Please retry in 7.5s.") == 7.5
    assert llm._retry_after({}, "", default=30) == 30
