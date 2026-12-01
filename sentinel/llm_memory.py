# sentinel/llm_memory.py
# Saved LLM answers, so a demo still shows the LLM's diagnosis when every
# provider is out of quota (or offline).
#
# Every answer an LLM gives — a root-cause diagnosis for a failure signature,
# or a parsed address — is written to data/llm_memory.json. When no provider
# can answer, the saved answer for the same signature is replayed instead of
# dropping straight to the rule engine. Replayed answers are clearly marked
# ("replayed": true) and still go through the same validation and policy
# engine as a live answer.
#
# The predefined scenarios produce the same failure signatures every run, so
# running each scenario once with a working key is enough to "memorise" them.
#
#   py -m sentinel.llm_memory            show what is saved
#   py -m sentinel.llm_memory import     also save LLM diagnoses from past incidents (data/sentinel.db)
#
# Override the file with SENTINEL_LLM_MEMORY. Set SENTINEL_LLM_MEMORY=off to disable.

import json
import os
import threading
import time
from pathlib import Path
from typing import Optional

PATH = os.environ.get(
    "SENTINEL_LLM_MEMORY",
    str(Path(__file__).resolve().parent.parent / "data" / "llm_memory.json"))
ENABLED = PATH.strip().lower() != "off"

_lock = threading.Lock()
_data: Optional[dict] = None


def _load() -> dict:
    global _data
    if _data is None:
        _data = {"diagnosis": {}, "address": {}}
        if ENABLED:
            try:
                loaded = json.loads(Path(PATH).read_text(encoding="utf-8"))
                for kind in _data:
                    _data[kind].update(loaded.get(kind) or {})
            except (OSError, ValueError):
                pass
    return _data


def _save():
    if not ENABLED:
        return
    p = Path(PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(_data, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    tmp.replace(p)


def remember(kind: str, key: str, answer: dict) -> None:
    """Save an LLM answer (only real LLM answers — never replayed ones)."""
    if not ENABLED or answer.get("_replayed"):
        return
    with _lock:
        d = _load()
        d[kind][key] = {**answer, "_saved_at": round(time.time())}
        try:
            _save()
        except OSError:
            pass          # a read-only disk must never break recovery


def recall(kind: str, key: str) -> Optional[dict]:
    """The saved answer for this key, marked as replayed, or None."""
    if not ENABLED:
        return None
    with _lock:
        hit = _load()[kind].get(key)
    return {**hit, "_replayed": True} if hit else None


def count() -> dict:
    with _lock:
        return {k: len(v) for k, v in _load().items()}


def _import_from_db() -> int:
    """Save the LLM diagnoses already stored with past incidents."""
    import sqlite3
    from sentinel import storage
    from sentinel.analysis.llm_root_cause import signature_key
    from sentinel.telemetry.models import DetectedFailure
    if not Path(storage.DB_PATH).exists():
        return 0
    n = 0
    conn = sqlite3.connect(storage.DB_PATH)
    for (rec,) in conn.execute("SELECT record FROM incidents ORDER BY id"):
        r = json.loads(rec)
        rc = r.get("root_cause") or {}
        if rc.get("source") in (None, "rules") or rc.get("replayed"):
            continue
        try:
            f = DetectedFailure(**r["failure"])
        except Exception:
            continue
        remember("diagnosis", signature_key(f), {
            "failing_hop": rc["failing_hop"], "cause": rc["cause"], "evidence": rc["evidence"],
            "confidence": rc["confidence"], "suggested_action": rc["suggested_action"],
            "reasoning": rc.get("reasoning") or "", "_provider": rc["source"]})
        n += 1
    conn.close()
    return n


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "import":
        print(f"Imported {_import_from_db()} LLM diagnoses from past incidents.")
    d = _load()
    print(f"Saved LLM answers in {PATH}:")
    print(f"  diagnoses: {len(d['diagnosis'])}")
    for k, v in sorted(d["diagnosis"].items()):
        print(f"    [{v.get('_provider', '?'):>6}] {v.get('suggested_action', '?'):<16} {k[:90]}")
    print(f"  addresses: {len(d['address'])}")
    for k in sorted(d["address"]):
        print(f"    {k}")
