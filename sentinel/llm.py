# sentinel/llm.py
# Thin wrapper around the Claude API (Anthropic Python SDK) used by the
# root-cause agent and the address enricher.
#
# Design rules:
#   - Claude is OPTIONAL. With no credentials, or on any API problem, callers
#     get LLMUnavailable and fall back to the deterministic rule engine, so the
#     POC always runs (offline demos included).
#   - Claude only ever *recommends*. Every action still goes through the policy
#     engine, which decides what may run automatically.
#   - Output is schema-constrained JSON (structured outputs), validated again
#     by the caller before use.
#
# Configuration (environment variables):
#   ANTHROPIC_API_KEY     — enables Claude (or ANTHROPIC_AUTH_TOKEN / a profile)
#   SENTINEL_LLM          — "auto" (default: use Claude if credentials exist) | "off"
#   SENTINEL_LLM_MODEL    — default "claude-opus-5-5"
#   SENTINEL_LLM_EFFORT   — default "low" (diagnosis is a short, focused task)
#   SENTINEL_LLM_TIMEOUT  — seconds per request, default 25

import json, os, time
from pathlib import Path
from typing import Optional

try:
    import anthropic
except ImportError:          # SDK not installed → rules only
    anthropic = None

MODEL = os.environ.get("SENTINEL_LLM_MODEL", "claude-opus-5-5")
MODE = os.environ.get("SENTINEL_LLM", "auto").strip().lower()
EFFORT = os.environ.get("SENTINEL_LLM_EFFORT", "low")
TIMEOUT = float(os.environ.get("SENTINEL_LLM_TIMEOUT", "25"))

# Re-run a declined request on a fallback model inside the same call
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMUnavailable(Exception):
    """Claude could not produce a usable answer — caller must fall back."""


_client = None
_disabled_reason: Optional[str] = None
_stats = {"calls": 0, "ok": 0, "failed": 0, "total_latency_s": 0.0}


def _credentials_present() -> bool:
    env = os.environ
    if env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN") or env.get("ANTHROPIC_PROFILE"):
        return True
    # `ant auth login` stores a profile the SDK picks up automatically
    return (Path.home() / ".config" / "anthropic").exists()


def _why_disabled() -> Optional[str]:
    if _disabled_reason:
        return _disabled_reason
    if MODE == "off":
        return "disabled by SENTINEL_LLM=off"
    if anthropic is None:
        return "anthropic SDK not installed (pip install anthropic)"
    if not _credentials_present():
        return "no Claude API credentials (set ANTHROPIC_API_KEY)"
    return None


def enabled() -> bool:
    return _why_disabled() is None


def status() -> dict:
    reason = _why_disabled()
    calls = _stats["calls"]
    return {
        "enabled": reason is None,
        "provider": "Claude (Anthropic)",
        "model": MODEL,
        "effort": EFFORT,
        "reason": reason,
        "calls": calls,
        "ok": _stats["ok"],
        "failed": _stats["failed"],
        "avg_latency_s": round(_stats["total_latency_s"] / _stats["ok"], 2) if _stats["ok"] else None,
    }


def _get_client():
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(timeout=TIMEOUT, max_retries=1)
    return _client


async def structured(system: str, user: str, schema: dict, max_tokens: int = 4000) -> dict:
    """
    Ask Claude for a JSON object matching `schema`.
    Raises LLMUnavailable on any failure (caller falls back to rules).
    """
    global _disabled_reason
    reason = _why_disabled()
    if reason:
        raise LLMUnavailable(reason)

    _stats["calls"] += 1
    t0 = time.time()
    try:
        response = await _get_client().beta.messages.create(
            model=MODEL,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={
                "effort": EFFORT,
                "format": {"type": "json_schema", "schema": schema},
            },
            betas=[_FALLBACK_BETA],
            fallbacks="default",
        )
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
        # Bad key: stop trying for the rest of this run, don't spam the API
        _disabled_reason = f"Claude credentials rejected ({type(e).__name__})"
        _stats["failed"] += 1
        raise LLMUnavailable(_disabled_reason) from e
    except anthropic.APIError as e:
        # Rate limits, timeouts, 5xx, network — transient: fall back this time
        _stats["failed"] += 1
        raise LLMUnavailable(f"{type(e).__name__}: {e}") from e

    if response.stop_reason in ("refusal", "max_tokens"):
        _stats["failed"] += 1
        raise LLMUnavailable(f"stop_reason={response.stop_reason}")

    text = next((b.text for b in response.content if b.type == "text"), None)
    try:
        data = json.loads(text) if text else None
    except json.JSONDecodeError as e:
        _stats["failed"] += 1
        raise LLMUnavailable("response was not valid JSON") from e
    if not isinstance(data, dict):
        _stats["failed"] += 1
        raise LLMUnavailable("empty response")

    _stats["ok"] += 1
    _stats["total_latency_s"] += time.time() - t0
    return data
