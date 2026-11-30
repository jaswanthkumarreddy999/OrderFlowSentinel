# sentinel/llm.py
# LLM provider chain used by the root-cause agent and the address enricher.
#
#   Claude (Anthropic)  →  Gemini (Google AI Studio)  →  rule engine
#
# Each request goes to the first provider that is configured; if it fails
# (no credit, rate limit, network, refusal), the next one is tried. If none
# can answer, callers get LLMUnavailable and use the deterministic rules,
# so the POC always runs — offline demos included.
#
# Design rules:
#   - LLMs only *recommend*. The policy engine decides what may run automatically.
#   - Output is schema-constrained JSON, validated again by the caller.
#   - API keys are read from the environment (or, on Windows, from the user
#     variables saved with `setx`), never from code or the repository.
#
# Configuration (environment variables):
#   SENTINEL_LLM            "auto" (default) | "off"
#   SENTINEL_LLM_PROVIDERS  order to try, default "claude,gemini"
#   ANTHROPIC_API_KEY       enables Claude
#   SENTINEL_LLM_MODEL      Claude model, default "claude-opus-5-5"
#   SENTINEL_LLM_EFFORT     Claude effort, default "low"
#   GEMINI_API_KEY          enables Gemini (GOOGLE_API_KEY also accepted)
#   GEMINI_API_KEYS         optional: several keys, comma-separated, tried in turn
#                           (quota is per Google Cloud project, so use keys from
#                           different projects to add capacity)
#   GEMINI_MODELS           models tried in turn (comma-separated), default
#                           "gemini-3.5-flash-lite" — measured ~1 s per answer; larger
#                           models took 4-30 s or were overloaded, too slow for a live demo
#
# Keys can be changed at any time with `setx` — Sentinel re-reads them on every
# request (Windows user variables take precedence), so no restart is needed.
# Check keys and quota before a demo:  py -m sentinel.llm_check
#   GEMINI_THINKING_LEVEL   default "low"; set to "" to leave it to the model
#   SENTINEL_LLM_TIMEOUT    seconds per request, default 12 (a slow answer must not
#                           stall recovery — on timeout the next slot / the rules answer)

import json
import os
import time
from pathlib import Path
from typing import Optional

import httpx

try:
    import anthropic
except ImportError:          # SDK not installed → Claude unavailable
    anthropic = None

MODE = os.environ.get("SENTINEL_LLM", "auto").strip().lower()
ORDER = [p.strip().lower() for p in
         os.environ.get("SENTINEL_LLM_PROVIDERS", "claude,gemini").split(",") if p.strip()]
TIMEOUT = float(os.environ.get("SENTINEL_LLM_TIMEOUT", "12"))

CLAUDE_MODEL = os.environ.get("SENTINEL_LLM_MODEL", "claude-opus-5-5")
CLAUDE_EFFORT = os.environ.get("SENTINEL_LLM_EFFORT", "low")
GEMINI_MODELS = [m.strip() for m in os.environ.get(
    "GEMINI_MODELS", os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
).split(",") if m.strip()]
GEMINI_MODEL = GEMINI_MODELS[0]
GEMINI_THINKING = os.environ.get("GEMINI_THINKING_LEVEL", "low")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GEMINI_API_REVISION = "2026-05-20"

# Kept for callers that show "the" model; reflects the first configured provider
MODEL = CLAUDE_MODEL


class LLMUnavailable(Exception):
    """No provider could produce a usable answer — caller must fall back."""


class RateLimited(LLMUnavailable):
    """Provider quota hit — skip it until `retry_after` seconds have passed."""
    def __init__(self, message: str, retry_after: float = 30.0):
        super().__init__(message)
        self.retry_after = max(1.0, min(retry_after, 86400.0))


def _retry_after(headers, text: str = "", default: float = 30.0) -> float:
    try:
        return float(headers.get("retry-after"))
    except (TypeError, ValueError):
        pass
    import re
    m = re.search(r"retry in ([\d.]+)\s*s", text or "", re.I)
    if m:
        return float(m.group(1))
    if re.search(r"per[ _-]?day|daily", text or "", re.I):
        return _seconds_until_pacific_midnight()
    return default


def _seconds_until_pacific_midnight() -> float:
    """Daily (RPD) quotas reset at midnight Pacific time (UTC-8; UTC-7 in summer)."""
    from datetime import datetime, timedelta, timezone
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("America/Los_Angeles")
    except Exception:
        tz = timezone(timedelta(hours=-8))
    now = datetime.now(tz)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)
    return (nxt - now).total_seconds()


def _user_var(name: str) -> Optional[str]:
    """A Windows user variable saved with `setx` (read live from the registry)."""
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            v, _ = winreg.QueryValueEx(k, name)
            return v or None
    except OSError:
        return None


def _secret(*names: str) -> Optional[str]:
    """
    Read a key, freshly on every call so a changed key takes effect without a
    restart. A key saved with `setx` wins over the process environment, which
    may still hold an old value from when the app was started.
    """
    for n in names:
        v = _user_var(n) or os.environ.get(n)
        if v:
            return v.strip()
    return None


def _secret_list(list_name: str, *single_names: str) -> list:
    """All configured keys: the comma-separated list first, then single keys."""
    keys = []
    raw = _user_var(list_name) or os.environ.get(list_name) or ""
    for k in raw.replace(";", ",").split(","):
        if k.strip() and k.strip() not in keys:
            keys.append(k.strip())
    for n in single_names:
        v = _secret(n)
        if v and v not in keys:
            keys.append(v)
    return keys


def _fingerprint(key: str) -> str:
    """Short, non-reversible id for a key — safe to show in logs and the dashboard."""
    import hashlib
    return hashlib.sha256(key.encode()).hexdigest()[:6]


class _Provider:
    name = "?"
    label = "?"

    def __init__(self):
        self.disabled_reason: Optional[str] = None
        self.cooldown_until = 0.0      # set when the provider rate-limits us
        self.stats = {"calls": 0, "ok": 0, "failed": 0, "rate_limited": 0, "latency_s": 0.0}

    def cooling_down(self) -> float:
        return max(0.0, self.cooldown_until - time.time())

    @property
    def model(self) -> str: ...

    def why_unavailable(self) -> Optional[str]: ...

    async def _call(self, system: str, user: str, schema: dict, max_tokens: int) -> dict: ...

    def status(self) -> dict:
        reason = self.disabled_reason or self.why_unavailable()
        ok = self.stats["ok"]
        return {"name": self.name, "label": self.label, "model": self.model,
                "enabled": reason is None, "reason": reason,
                "calls": self.stats["calls"], "ok": ok, "failed": self.stats["failed"],
                "rate_limited": self.stats["rate_limited"],
                "cooling_down_s": round(self.cooling_down(), 1),
                "avg_latency_s": round(self.stats["latency_s"] / ok, 2) if ok else None}

    async def structured(self, system, user, schema, max_tokens) -> dict:
        self.stats["calls"] += 1
        t0 = time.time()
        try:
            data = await self._call(system, user, schema, max_tokens)
        except RateLimited as e:
            # Don't hammer a provider that is out of quota: skip it for a while
            self.stats["failed"] += 1
            self.stats["rate_limited"] += 1
            self.cooldown_until = time.time() + e.retry_after
            raise
        except LLMUnavailable:
            self.stats["failed"] += 1
            raise
        self.stats["ok"] += 1
        self.stats["latency_s"] += time.time() - t0
        return data


class ClaudeProvider(_Provider):
    name, label = "claude", "Claude"
    _client = None
    _client_key = None
    _rejected: set = set()      # fingerprints of keys the API refused

    @property
    def model(self):
        return CLAUDE_MODEL

    def why_unavailable(self):
        if anthropic is None:
            return "anthropic SDK not installed"
        key = _secret("ANTHROPIC_API_KEY")
        if key and _fingerprint(key) in self._rejected:
            return f"Claude key {_fingerprint(key)} was rejected — save a new one with setx"
        if not (key or _secret("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_PROFILE")
                or (Path.home() / ".config" / "anthropic").exists()):
            return "no ANTHROPIC_API_KEY"
        return None

    async def _call(self, system, user, schema, max_tokens):
        key = _secret("ANTHROPIC_API_KEY")
        if self._client is None or key != self._client_key:      # key changed → new client
            self._client = anthropic.AsyncAnthropic(api_key=key, timeout=TIMEOUT, max_retries=1) \
                if key else anthropic.AsyncAnthropic(timeout=TIMEOUT, max_retries=1)
            self._client_key = key
        try:
            response = await self._client.beta.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": CLAUDE_EFFORT,
                               "format": {"type": "json_schema", "schema": schema}},
                # On a policy decline, re-run on a fallback model in the same call
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
            if key:
                self._rejected.add(_fingerprint(key))
            raise LLMUnavailable(f"Claude key rejected ({type(e).__name__})") from e
        except anthropic.RateLimitError as e:
            raise RateLimited("Claude rate limited", _retry_after(e.response.headers)) from e
        except anthropic.APIError as e:
            raise LLMUnavailable(f"Claude: {type(e).__name__}: {e}") from e
        if response.stop_reason in ("refusal", "max_tokens"):
            raise LLMUnavailable(f"Claude stop_reason={response.stop_reason}")
        text = next((b.text for b in response.content if b.type == "text"), None)
        return _parse_json(text, "Claude")


class GeminiProvider(_Provider):
    """
    Google Gemini via the Interactions API (REST, structured JSON output).

    Tries every (key, model) slot in turn: when one hits its quota it cools
    down (until the next minute, or until the daily reset) and the next slot
    is used. A rejected key is skipped until it is replaced.
    """
    name, label = "gemini", "Gemini"

    def __init__(self):
        super().__init__()
        self.slot_cooldown: dict = {}   # (key_fp, model) → time it may be used again
        self.rejected: set = set()      # key fingerprints the API refused
        self.slot_stats: dict = {}      # (key_fp, model) → {"ok", "limited"}

    @property
    def model(self):
        return GEMINI_MODEL

    def keys(self) -> list:
        return _secret_list("GEMINI_API_KEYS", "GOOGLE_API_KEY", "GEMINI_API_KEY")

    def cooling_down(self) -> float:
        """0 if any key/model slot is ready (e.g. a newly saved key), else the shortest wait."""
        now = time.time()
        waits = [self.slot_cooldown.get((fp, model), 0) - now for _, fp, model in self.slots()]
        if not waits or min(waits) <= 0:
            return 0.0
        return min(waits)

    def why_unavailable(self):
        keys = self.keys()
        if not keys:
            return "no GEMINI_API_KEY"
        if all(_fingerprint(k) in self.rejected for k in keys):
            return "all Gemini keys were rejected — save a new one with setx"
        return None

    def slots(self):
        """(key, key_fp, model) for every usable combination, in priority order."""
        for key in self.keys():
            fp = _fingerprint(key)
            if fp in self.rejected:
                continue
            for model in GEMINI_MODELS:
                yield key, fp, model

    def slot_status(self) -> list:
        now = time.time()
        out = []
        for i, key in enumerate(self.keys(), 1):
            fp = _fingerprint(key)
            for model in GEMINI_MODELS:
                wait = self.slot_cooldown.get((fp, model), 0) - now
                st = self.slot_stats.get((fp, model), {"ok": 0, "limited": 0})
                out.append({"key": f"key {i} ({fp})", "model": model,
                            "state": "rejected" if fp in self.rejected
                                     else f"quota hit — resumes in {wait:.0f}s" if wait > 0 else "ready",
                            "ok": st["ok"], "rate_limited": st["limited"]})
        return out

    def status(self) -> dict:
        st = super().status()
        st["models"] = GEMINI_MODELS
        st["keys"] = len(self.keys())
        st["slots"] = self.slot_status()
        return st

    async def _call(self, system, user, schema, max_tokens):
        waits, errors = [], []
        for key, fp, model in self.slots():
            if fp in self.rejected:          # rejected earlier in this loop
                continue
            wait = self.slot_cooldown.get((fp, model), 0) - time.time()
            if wait > 0:
                waits.append(wait)
                continue
            stats = self.slot_stats.setdefault((fp, model), {"ok": 0, "limited": 0})
            try:
                data = await self._call_one(key, model, system, user, schema, max_tokens)
            except RateLimited as e:
                stats["limited"] += 1
                self.slot_cooldown[(fp, model)] = time.time() + e.retry_after
                waits.append(e.retry_after)
                errors.append(f"{model}@{fp}: rate limited")
                continue
            except _KeyRejected as e:
                self.rejected.add(fp)
                errors.append(f"key {fp} rejected ({e})")
                continue
            stats["ok"] += 1
            data["_model"] = model
            return data
        if waits:
            raise RateLimited("Gemini: every key/model is at its quota (" + "; ".join(errors) + ")",
                              retry_after=min(waits))
        raise LLMUnavailable("; ".join(errors) or "no usable Gemini key")

    async def _call_one(self, key, model, system, user, schema, max_tokens):
        body = {
            "model": model,
            "system_instruction": system,
            "input": user,
            "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
            "generation_config": {"max_output_tokens": max_tokens},
            "store": False,        # don't retain these interactions server-side
        }
        if GEMINI_THINKING:
            body["generation_config"]["thinking_level"] = GEMINI_THINKING
        headers = {"x-goog-api-key": key,
                   "Content-Type": "application/json",
                   "Api-Revision": GEMINI_API_REVISION}
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                resp = await client.post(GEMINI_URL, json=body, headers=headers)
                if resp.status_code == 400 and "thinking" in resp.text.lower() and GEMINI_THINKING:
                    # Model doesn't accept a thinking level — retry without it
                    body["generation_config"].pop("thinking_level", None)
                    resp = await client.post(GEMINI_URL, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise LLMUnavailable(f"Gemini: {type(e).__name__}: {e}") from e

        if resp.status_code in (401, 403):
            raise _KeyRejected(f"HTTP {resp.status_code}")
        if resp.status_code == 400 and "api key" in resp.text.lower():
            raise _KeyRejected("invalid API key")
        if resp.status_code == 429:
            msg = _error_message(resp)
            raise RateLimited(f"Gemini rate limited: {msg}", _retry_after(resp.headers, msg))
        if resp.status_code >= 400:
            raise LLMUnavailable(f"Gemini HTTP {resp.status_code}: {_error_message(resp)}")
        try:
            data = resp.json()
        except ValueError as e:
            raise LLMUnavailable("Gemini returned non-JSON") from e
        return _parse_json(_gemini_text(data), "Gemini")


class _KeyRejected(Exception):
    pass


def _error_message(resp) -> str:
    try:
        return str(resp.json().get("error", {}).get("message", ""))[:200]
    except Exception:
        return resp.text[:200]


def _gemini_text(interaction: dict) -> Optional[str]:
    """Text of the last model step that contains text (steps[-1].content[*].text)."""
    for step in reversed(interaction.get("steps") or []):
        parts = [c.get("text") for c in (step.get("content") or [])
                 if isinstance(c, dict) and isinstance(c.get("text"), str)]
        if parts:
            return "".join(parts)
    return interaction.get("output_text")


def _parse_json(text: Optional[str], who: str) -> dict:
    if not text:
        raise LLMUnavailable(f"{who} returned no text")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMUnavailable(f"{who} returned invalid JSON") from e
    if not isinstance(data, dict):
        raise LLMUnavailable(f"{who} returned a non-object")
    return data


PROVIDERS = {p.name: p for p in (ClaudeProvider(), GeminiProvider())}


def _chain():
    return [PROVIDERS[n] for n in ORDER if n in PROVIDERS]


def _available():
    if MODE == "off":
        return []
    return [p for p in _chain()
            if not (p.disabled_reason or p.why_unavailable()) and not p.cooling_down()]


def enabled() -> bool:
    return bool(_available())


def status() -> dict:
    chain = [p.status() for p in _chain()]
    configured = [] if MODE == "off" else [
        p for p in _chain() if not (p.disabled_reason or p.why_unavailable())]
    active = configured[0] if configured else None
    reason = None
    if not active:
        reason = "disabled by SENTINEL_LLM=off" if MODE == "off" else \
                 "; ".join(f"{s['label']}: {s['reason']}" for s in chain) or "no providers configured"
    ok = sum(s["ok"] for s in chain)
    lat = sum(p.stats["latency_s"] for p in _chain())
    return {
        "enabled": active is not None,
        "provider": active.label if active else None,
        "model": active.model if active else None,
        "effort": CLAUDE_EFFORT if active and active.name == "claude" else None,
        "chain": [s["label"] for s in chain if s["enabled"]],
        "providers": chain,
        "reason": reason,
        "calls": sum(s["calls"] for s in chain),
        "ok": ok,
        "failed": sum(s["failed"] for s in chain),
        "avg_latency_s": round(lat / ok, 2) if ok else None,
    }


async def structured(system: str, user: str, schema: dict, max_tokens: int = 4000) -> dict:
    """
    Ask the first available provider for a JSON object matching `schema`,
    falling through the chain on failure. The result carries "_provider"
    and "_model" keys saying who answered. Raises LLMUnavailable if none can.
    """
    errors = []
    for p in _available():
        try:
            data = await p.structured(system, user, schema, max_tokens)
        except LLMUnavailable as e:
            errors.append(str(e))
            continue
        data["_provider"] = p.name
        data.setdefault("_model", p.model)
        return data
    raise LLMUnavailable("; ".join(errors) or status()["reason"] or "no LLM provider available")


def unavailable_reason() -> str:
    """Why no provider can be used right now (for the rules-fallback note)."""
    if MODE == "off":
        return "disabled by SENTINEL_LLM=off"
    cooling = [p for p in _chain() if p.cooling_down() and not (p.disabled_reason or p.why_unavailable())]
    if cooling:
        return "; ".join(f"{p.label} rate-limited, retrying in {p.cooling_down():.0f}s" for p in cooling)
    return status()["reason"] or "no LLM provider available"
