"""
sentinel/llm_check.py — check every LLM key and model before a demo.

    py -m sentinel.llm_check

Makes one tiny request per key/model (a few tokens each), then prints which
ones are ready, rate-limited or rejected, and when the free daily quota resets.
Keys are never printed — only a short fingerprint to tell them apart.
"""

import asyncio
import sys
import time
from datetime import datetime, timedelta, timezone

from sentinel import llm

PROBE_SYSTEM = "You are a health check. Reply with the JSON object requested."
PROBE_USER = 'Return {"ok": true}.'
PROBE_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"], "additionalProperties": False}

GREEN, RED, YELLOW, DIM, RESET = "\033[92m", "\033[91m", "\033[93m", "\033[90m", "\033[0m"


def _reset_time_ist() -> str:
    secs = llm._seconds_until_pacific_midnight()
    ist = timezone(timedelta(hours=5, minutes=30))
    at = datetime.now(ist) + timedelta(seconds=secs)
    return f"{at:%d %b, %I:%M %p} IST (in {secs / 3600:.1f} h)"


async def probe_gemini(g: llm.GeminiProvider) -> int:
    ready = 0
    keys = g.keys()
    if not keys:
        print(f"  {DIM}Gemini: no key saved — setx GEMINI_API_KEY \"your-key\"{RESET}")
        return 0
    print(f"  Gemini: {len(keys)} key(s) × {len(llm.GEMINI_MODELS)} model(s)")
    for i, key in enumerate(keys, 1):
        fp = llm._fingerprint(key)
        for model in llm.GEMINI_MODELS:
            label = f"key {i} ({fp}) · {model}"
            t0 = time.time()
            try:
                await g._call_one(key, model, PROBE_SYSTEM, PROBE_USER, PROBE_SCHEMA, 50)
                print(f"    {GREEN}✓ ready{RESET}        {label}  {DIM}{time.time() - t0:.1f}s{RESET}")
                ready += 1
            except llm.RateLimited as e:
                print(f"    {YELLOW}⏳ quota hit{RESET}    {label}  {DIM}resumes in ~{e.retry_after:.0f}s{RESET}")
            except llm._KeyRejected as e:
                print(f"    {RED}✗ rejected{RESET}     {label}  {DIM}{e} — replace this key{RESET}")
                break                       # same key fails for every model
            except llm.LLMUnavailable as e:
                print(f"    {RED}✗ error{RESET}        {label}  {DIM}{str(e)[:90]}{RESET}")
    return ready


async def probe_claude(c: llm.ClaudeProvider) -> int:
    reason = c.why_unavailable()
    if reason:
        print(f"  {DIM}Claude: not configured ({reason}){RESET}")
        return 0
    t0 = time.time()
    try:
        await c._call(PROBE_SYSTEM, PROBE_USER, PROBE_SCHEMA, 200)
        print(f"  Claude: {GREEN}✓ ready{RESET}  {llm.CLAUDE_MODEL}  {DIM}{time.time() - t0:.1f}s{RESET}")
        return 1
    except llm.RateLimited as e:
        print(f"  Claude: {YELLOW}⏳ rate limited{RESET}  {DIM}resumes in ~{e.retry_after:.0f}s{RESET}")
    except llm.LLMUnavailable as e:
        print(f"  Claude: {RED}✗ {str(e)[:100]}{RESET}")
    return 0


async def main() -> int:
    print("\nOrderFlow Sentinel — LLM health check")
    print(f"  Provider order: {' → '.join(n.title() for n in llm.ORDER)} → rules\n")
    ready = 0
    for name in llm.ORDER:
        p = llm.PROVIDERS.get(name)
        if isinstance(p, llm.GeminiProvider):
            ready += await probe_gemini(p)
        elif isinstance(p, llm.ClaudeProvider):
            ready += await probe_claude(p)

    print()
    if ready:
        print(f"  {GREEN}{ready} LLM slot(s) ready.{RESET} Diagnosis will use the first ready one;")
        print("  if all hit their quota, Sentinel falls back to the rule engine automatically.")
    else:
        print(f"  {YELLOW}No LLM ready — the demo will run on the rule engine (still fully working).{RESET}")
    print(f"\n  Free daily quota resets: {_reset_time_ist()}")
    print("  Live usage & limits: https://aistudio.google.com/rate-limit")
    print("  Change a key anytime:  setx GEMINI_API_KEY \"new-key\"   (no restart needed)\n")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
