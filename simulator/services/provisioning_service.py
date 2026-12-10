# simulator/services/provisioning_service.py
# Provisioning / Activation Service — activates the order and notifies

import asyncio
import time
import httpx
import re
from fastapi import FastAPI, Request
from pydantic import BaseModel
from simulator.config import SERVICE_URLS, SLA_THRESHOLDS
from simulator.services.common import (
    pooled,
    handoff_headers,
    emit_event, FaultState, TruthLog, make_router, stage_started, mark_recovery_requests
)

SERVICE = "provisioning"
app = FastAPI(title="Provisioning Service")
fault = FaultState()      # types: None | "504" | "address_reject" | "delay"
truth = TruthLog(SERVICE)
app.include_router(make_router(SERVICE, fault, truth))
mark_recovery_requests(app)


# Field-engineer calendar (simulated). The slot the customer booked, and the
# next open slots with an engineer assigned.
BOOKED_SLOT = "today, 2-4 PM"
OPEN_SLOTS = [
    {"slot": "tomorrow, 10 AM-12 PM", "hours_ahead": 20},
    {"slot": "tomorrow, 4-6 PM", "hours_ahead": 26},
    {"slot": "in 3 days, 10 AM-12 PM", "hours_ahead": 68},
]


@app.get("/slots")
async def open_slots():
    """Next installation slots that have a field engineer free."""
    return {"booked": BOOKED_SLOT, "open": OPEN_SLOTS}


# Courier pickups (simulated). Under the "no_courier" fault the promised pickup
# is gone but later ones are open; under "no_courier_week" nothing is free.
COURIER_PICKUPS = [
    {"pickup": "tomorrow, 10 AM", "days_late": 1},
    {"pickup": "in 2 days, 10 AM", "days_late": 2},
]


@app.get("/courier-slots")
async def courier_slots():
    """Next courier pickups that still have capacity."""
    if fault.type == "no_courier_week":
        return {"open": []}
    return {"open": COURIER_PICKUPS}


class OrderPayload(BaseModel):
    order_id: str
    customer_id: str
    product_id: str
    quantity: int
    address: str


VALID_PINCODE_RE = re.compile(r'\b[1-9]\d{5}\b')

def is_bad_address(address: str) -> bool:
    """
    Rejects ONLY clearly unrecoverable addresses:
    - Contains the demo 'bad' / 'no-postcode' keywords (whole word boundary)
    - Has no letters at all
    - Is shorter than 8 chars

    Everything else passes through — the enrich_action uses India Post API
    to look up and correct the pincode for ANY Indian city dynamically.
    """
    addr  = address.strip()
    lower = addr.lower()
    if re.search(r'\bbad\b', lower) or "no-postcode" in lower:
        return True
    if len(addr) < 8:
        return True
    if not re.search(r'[a-zA-Z]', addr):
        return True
    return False


# ── Pincode verification cache ────────────────────────────────────────────────
_pin_cache: dict = {}   # pincode → list of geographic terms


async def get_geo_for_pincode(pin: str):
    """
    Call India Post API and return ALL geographic identifiers for a pincode:
    district, block, division, town names, state.
    This lets us match sub-cities like Rayachoti (Block) under Cuddapah (District).
    """
    if pin in _pin_cache:
        return _pin_cache[pin]
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            r = await client.get(f"https://api.postalpincode.in/pincode/{pin}")
            data = r.json()
        if data and data[0].get("Status") == "Success" and data[0].get("PostOffice"):
            geo_terms = set()
            for po in data[0]["PostOffice"]:
                for field in ("District", "Block", "Division", "Name", "Region", "State"):
                    val = po.get(field, "")
                    if val:
                        geo_terms.add(val.lower().strip())
            result = list(geo_terms)
            _pin_cache[pin] = result
            return result
    except Exception:
        pass
    _pin_cache[pin] = []
    return []


async def validate_pincode_for_address(address: str):
    """
    Returns (is_valid, reason).
    Checks if the pincode in the address is geographically consistent
    with the city/town mentioned. Checks district, block, division and
    post office names — so sub-cities like Rayachoti (block of Cuddapah)
    are accepted correctly.
    """
    pin_match = VALID_PINCODE_RE.search(address)
    if not pin_match:
        return False, "No valid 6-digit pincode found in address"

    pin = pin_match.group()

    # Reject obvious placeholder pincodes
    is_placeholder = (
        pin in ("000000", "123456", "999999", "111111",
                "222222", "333333", "444444", "555555",
                "666666", "777777", "888888") or
        len(set(pin)) == 1
    )
    if is_placeholder:
        return False, f"Pincode '{pin}' is a placeholder — not a real Indian pincode"

    # Get all geographic terms for this pincode from India Post API
    geo_terms = await get_geo_for_pincode(pin)

    if not geo_terms:
        # API unavailable — fail open (accept the address)
        return True, "Pincode API unavailable — accepted"

    # Build the address text without the pincode for matching
    addr_lower = re.sub(r'\b\d{6}\b', '', address.lower()).strip()

    # Check 1: direct match — any geo term appears in the address
    for term in geo_terms:
        if len(term) >= 4 and term in addr_lower:
            return True, f"Pincode {pin} verified (matched: '{term}')"

    # Check 2: alias map — handles renamed/aliased districts
    DISTRICT_ALIASES = {
        "cuddapah":      ["kadapa", "cuddapah", "rayachoti", "proddatur",
                          "jammalamadugu", "badvel", "mydukur", "pulivendla"],
        "visakhapatnam": ["vizag", "visakhapatnam", "vishakapatnam"],
        "west godavari": ["eluru", "bhimavaram"],
        "east godavari": ["kakinada", "rajahmundry", "amalapuram"],
        "krishna":       ["vijayawada", "machilipatnam", "gudivada"],
        "guntur":        ["guntur", "narasaraopet", "tenali", "sattenapalle"],
        "prakasam":      ["ongole", "markapur", "kandukur"],
        "nellore":       ["nellore", "sullurpeta", "kavali"],
        "chittoor":      ["tirupati", "tirupathi", "thirupati", "chittoor",
                          "madanapalle"],
        "anantapur":     ["anantapur", "hindupur", "guntakal", "dharmavaram"],
        "kurnool":       ["kurnool", "nandyal", "adoni"],
        "srikakulam":    ["srikakulam", "amadalavalasa"],
        "vizianagaram":  ["vizianagaram", "bobbili"],
        "mumbai":        ["mumbai", "bombay", "thane", "bandra"],
        "bengaluru":     ["bangalore", "bengaluru"],
        "mysuru":        ["mysore", "mysuru"],
    }

    for district, aliases in DISTRICT_ALIASES.items():
        # Check if this pincode belongs to this district
        if district in geo_terms or any(a in geo_terms for a in aliases):
            # Check if the address mentions any alias for this district
            for alias in aliases:
                if alias in addr_lower:
                    return True, f"Pincode {pin} verified ({district} district includes '{alias}')"

    # No match found
    primary_district = next(
        (t for t in geo_terms
         if any(c.isalpha() for c in t) and len(t) > 3
         and t not in ("andhra pradesh","india","delivery","sub post office")),
        "unknown"
    )
    mentioned = "unknown"
    parts = [p.strip() for p in addr_lower.split(',') if p.strip()]
    if parts:
        mentioned = parts[-1].strip()

    return False, (
        f"Pincode mismatch: '{pin}' belongs to {primary_district}, "
        f"but address mentions '{mentioned}'"
    )


@app.post("/activate")
async def activate(order: OrderPayload, request: Request):
    start = time.time()
    await stage_started(SERVICE, order.order_id, request, start)

    # ── 1. Basic address sanity check ─────────────────────────────────────
    if is_bad_address(order.address):
        truth.record(order.order_id, "rejection", request,
                     reason="unrecoverable address format", injected=False)
        await emit_event({
            "order_id": order.order_id,
            "service":  "provisioning",
            "event":    "order_rejected",
            "timestamp": time.time(),
            "reason": (
                f"Address validation failed: '{order.address}' — "
                f"unrecoverable format. "
                f"Expected: Street, City, Pincode"
            ),
            "fixable": True
        })
        return {
            "status":  "rejected",
            "reason":  f"Address validation failed: '{order.address}' — unrecoverable format",
            "fixable": True
        }

    # ── 1b. Pincode validation via India Post API ─────────────────────────
    pin_valid, pin_reason = await validate_pincode_for_address(order.address)
    if not pin_valid:
        truth.record(order.order_id, "rejection", request,
                     reason=f"address: {pin_reason}", injected=False)
        await emit_event({
            "order_id": order.order_id,
            "service":  "provisioning",
            "event":    "order_rejected",
            "timestamp": time.time(),
            "reason":   f"Address validation failed: {pin_reason}. Address: '{order.address}'",
            "fixable":  True
        })
        return {
            "status":  "rejected",
            "reason":  f"Address validation failed: {pin_reason}",
            "fixable": True
        }

    # ── 2. Injected faults (from Fault Injector) ───────────────────────────
    if fault.fires("504"):
        truth.record(order.order_id, "api_error", request, code=504,
                     reason="provisioning gateway unreachable")
        await emit_event({
            "order_id": order.order_id, "service": "provisioning",
            "event": "api_error", "timestamp": time.time(),
            "status_code": 504,
            "error": "Gateway Timeout — provisioning gateway unreachable"
        })
        return {"status_code": 504, "detail": "Gateway Timeout"}

    if fault.fires("address_reject"):
        truth.record(order.order_id, "rejection", request,
                     reason="injected address rejection")
        await emit_event({
            "order_id": order.order_id, "service": "provisioning",
            "event": "order_rejected", "timestamp": time.time(),
            "reason": f"Address validation failed: '{order.address}' — unrecognised format",
            "fixable": True
        })
        return {
            "status":  "rejected",
            "reason":  f"Address validation failed: '{order.address}' — unrecognised format",
            "fixable": True
        }

    # Installation needs a field engineer. A rebooked slot (X-Install-Slot,
    # sent by Sentinel's reschedule action) has an engineer assigned.
    slot = request.headers.get("X-Install-Slot")
    if not slot and fault.fires("no_engineer"):
        reason = (f"No field engineer available for the booked installation slot "
                  f"({BOOKED_SLOT}) in this area")
        truth.record(order.order_id, "rejection", request, reason=reason)
        await emit_event({
            "order_id": order.order_id, "service": "provisioning",
            "event": "order_rejected", "timestamp": time.time(),
            "reason": reason, "fixable": True,
            "extra": {"booked_slot": BOOKED_SLOT},
        })
        return {"status": "rejected", "reason": reason, "fixable": True}
    slot = slot or BOOKED_SLOT

    # No courier can collect the parcel before the promised delivery date
    # (capacity, a strike, a closed hub). Retrying will not help; a later
    # pickup (X-Courier-Pickup, booked by Sentinel) can.
    if not request.headers.get("X-Courier-Pickup") and (
            fault.fires("no_courier") or fault.fires("no_courier_week")):
        reason = ("No courier can collect the order before the promised delivery date "
                  "(no pickup capacity in this area)")
        truth.record(order.order_id, "rejection", request, reason=reason)
        await emit_event({
            "order_id": order.order_id, "service": "provisioning",
            "event": "order_rejected", "timestamp": time.time(),
            "reason": reason, "fixable": False,
        })
        return {"status": "rejected", "reason": reason, "fixable": False}

    if fault.fires("delay"):
        truth.record(order.order_id, "delay", request,
                     reason="injected processing delay",
                     onset=start + SLA_THRESHOLDS[SERVICE])
        await asyncio.sleep(SLA_THRESHOLDS["provisioning"] + 6)

    # ── 3. Normal activation ───────────────────────────────────────────────
    await asyncio.sleep(0.5)

    message = "Your order has been activated!"
    if slot != BOOKED_SLOT:
        message = f"Your order is confirmed. Installation is booked for {slot}."
    downstream_start = time.time()
    try:
        async with pooled(timeout=SLA_THRESHOLDS["notification"]) as client:
            resp = await client.post(
                f"{SERVICE_URLS['notification']}/send",
                json={**order.model_dump(), "message": message},
                headers=handoff_headers(SERVICE, start),
            )
            notif_result = resp.json()
    except Exception as e:
        notif_result = {"status": "error", "detail": str(e)}
    downstream_time = time.time() - downstream_start

    await emit_event({
        "order_id": order.order_id, "service": "provisioning",
        "event": "order_activated", "timestamp": time.time(),
        "elapsed_seconds": round((time.time() - start) - downstream_time, 3),
        "notification": notif_result,
        "extra": {"install_slot": slot},
    })
    return {"status": "ok", "activated": True, "order_id": order.order_id,
            "install_slot": slot}


if __name__ == "__main__":
    import uvicorn
    from simulator.config import SERVICE_PORTS
    uvicorn.run("simulator.services.provisioning_service:app",
                host="0.0.0.0", port=SERVICE_PORTS["provisioning"], reload=False)
