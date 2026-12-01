# sentinel/resolution/address_llm.py
# Stage 2 address understanding: Claude parses a messy, real-world Indian
# address into structured parts (no commas needed, spelling variants and
# renamed cities handled). The India Post API remains the ground truth for
# the pincode — the model never supplies the final pincode itself.

from typing import Optional
from sentinel import llm, llm_memory

SYSTEM_PROMPT = """You are an Indian postal address expert inside an order-fulfilment system. \
Parse the address you are given into its parts, the way an experienced postal clerk would read it: \
missing commas, spelling variants (e.g. "rayachoty" → Rayachoti), old or alternate city names \
(e.g. Kadapa / Cuddapah, Bombay / Mumbai) and mixed ordering are all normal.

Return the place names with standard English spellings as India Post uses them. \
Copy any 6-digit number exactly as written into pincode_in_text — do NOT invent or correct a \
pincode; a separate service looks up the correct one. If a part is absent, return an empty string. \
If the text is not a usable address (no identifiable town or district), set is_address to false. \
Confidence is how sure you are about the town and district (0 to 1)."""

SCHEMA = {
    "type": "object",
    "properties": {
        "is_address":     {"type": "boolean"},
        "street":         {"type": "string"},
        "locality":       {"type": "string"},
        "town":           {"type": "string"},
        "district":       {"type": "string"},
        "state":          {"type": "string"},
        "pincode_in_text": {"type": "string"},
        "confidence":     {"type": "number"},
        "notes":          {"type": "string"},
    },
    "required": ["is_address", "street", "locality", "town", "district", "state",
                 "pincode_in_text", "confidence", "notes"],
    "additionalProperties": False,
}

_cache: dict = {}


async def parse_address(address: str) -> Optional[dict]:
    """
    Returns the parsed address dict. With no live LLM, a saved answer for the
    same address is replayed; with none saved, returns None (caller then uses
    the rule-based parser).
    """
    key = address.strip().lower()
    if key in _cache:
        return _cache[key]
    try:
        data = await llm.structured(SYSTEM_PROMPT, f"Address: {address}", SCHEMA, max_tokens=2000)
    except llm.LLMUnavailable:
        return llm_memory.recall("address", key)
    try:
        data["confidence"] = max(0.0, min(1.0, float(data.get("confidence", 0))))
    except (TypeError, ValueError):
        data["confidence"] = 0.0
    for k in ("street", "locality", "town", "district", "state", "pincode_in_text", "notes"):
        data[k] = str(data.get(k) or "").strip()
    _cache[key] = data
    llm_memory.remember("address", key, data)
    return data
