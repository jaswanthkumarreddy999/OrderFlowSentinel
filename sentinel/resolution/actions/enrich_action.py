# sentinel/resolution/actions/enrich_action.py
# Enriches / normalises the order address and resubmits ONCE.
# Uses India Post API (api.postalpincode.in) for dynamic city → pincode lookup.
# If the API call fails, falls back to a local cache.
# After one enrichment attempt, never retries — escalates if still rejected.

import httpx, re
from sentinel.telemetry.models import DetectedFailure, Resolution, ResolutionAction
from simulator.config import SERVICE_URLS
from sentinel.resolution.actions.retry_action import response_failed

# ── Local fallback cache (used only if India Post API is unreachable) ─────────
_LOCAL_PINCODE = {
    "mumbai": "400001", "delhi": "110001", "bangalore": "560001",
    "bengaluru": "560001", "hyderabad": "500001", "chennai": "600001",
    "kolkata": "700001", "pune": "411001", "ahmedabad": "380001",
    "jaipur": "302001", "surat": "395001", "lucknow": "226001",
    "nagpur": "440001", "indore": "452001", "bhopal": "462001",
    "visakhapatnam": "530001", "vizag": "530001", "patna": "800001",
    "vadodara": "390001", "noida": "201301", "ghaziabad": "201001",
    "coimbatore": "641001", "kochi": "682001", "chandigarh": "160001",
    "dehradun": "248001", "nellore": "524001", "vijayawada": "520001",
    "tirupati": "517501", "guntur": "522001", "kakinada": "533001",
    "rajahmundry": "533101", "kurnool": "518001", "anantapur": "515001",
    "mysore": "570001", "mysuru": "570001", "hubli": "580020",
    "mangalore": "575001", "belgaum": "590001", "shimoga": "577201",
    "amritsar": "143001", "ludhiana": "141001", "jalandhar": "144001",
    "bhubaneswar": "751001", "cuttack": "753001", "guwahati": "781001",
    "thiruvananthapuram": "695001", "kozhikode": "673001",
    "madurai": "625001", "tiruchirappalli": "620001", "salem": "636001",
    "nashik": "422001", "aurangabad": "431001", "solapur": "413001",
    "meerut": "250001", "agra": "282001", "varanasi": "221001",
    "allahabad": "211001", "prayagraj": "211001", "kanpur": "208001",
    "faridabad": "121001", "gurugram": "122001", "gurgaon": "122001",
    "ranchi": "834001", "jamshedpur": "831001",
}

# ── City alias map — handles renamed/alternate city names ─────────────────────
# Maps common name → official India Post name used in the API
CITY_ALIASES = {
    "kadapa":           "cuddapah",
    "cuddapah":         "cuddapah",
    "tirupathi":        "tirupati",    # common misspelling
    "thirupathi":       "tirupati",
    "thirupati":        "tirupati",
    "vizag":            "visakhapatnam",
    "bombay":           "mumbai",
    "calcutta":         "kolkata",
    "madras":           "chennai",
    "bangalore":        "bengaluru",
    "bengaluru":        "bengaluru",
    "mysore":           "mysuru",
    "mysuru":           "mysuru",
    "ooty":             "udhagamandalam",
    "pondicherry":      "puducherry",
    "cochin":           "ernakulam",
    "trivandrum":       "thiruvananthapuram",
    "calicut":          "kozhikode",
    "trichur":          "thrissur",
    "simla":            "shimla",
    "puna":             "pune",
    "new delhi":        "delhi",
    "gurugram":         "gurgaon",
}

# ── Direct pincode overrides for cities the API misidentifies ─────────────────
CITY_PINCODE_OVERRIDE = {
    "kadapa":    "516001",
    "cuddapah":  "516001",
    "vizag":     "530001",
}

# ── In-memory cache to avoid repeated API calls ────────────────────────────
_api_cache: dict = {}


# ── Spelling normaliser — handles common misspellings of Indian city names ─────
def normalize_city(name: str) -> list:
    """
    Returns a list of spelling variants to try, most likely first.
    Handles common Telugu/Tamil/Kannada romanisation differences.
    """
    n = name.strip().lower()
    variants = [n]

    # th → t  (tirupathi → tirupati)
    if n.endswith("thi"):
        variants.append(n[:-1])          # tirupathi → tirupati
    if n.endswith("hi"):
        variants.append(n[:-1])          # nellorehi → nelloreh (edge)
    if "thi" in n:
        variants.append(n.replace("thi", "ti"))   # tirupathi → tirupati
    if "puram" in n:
        variants.append(n.replace("puram", "pur"))
    # Double vowel normalisation
    if "aa" in n:
        variants.append(n.replace("aa", "a"))
    if "ee" in n:
        variants.append(n.replace("ee", "i"))
    # Remove duplicates while preserving order
    seen = set()
    result = []
    for v in variants:
        v = v.title()
        if v not in seen:
            seen.add(v)
            result.append(v)
    return result


def score_post_office(po: dict, city_lower: str) -> int:
    """
    Score a post office result — higher = better match.
    Returns -1 if the result is clearly wrong (different city entirely).
    """
    name     = po.get("Name", "").lower()
    district = po.get("District", "").lower()
    division = po.get("Division", "").lower()
    branch   = po.get("BranchType", "")
    delivery = po.get("DeliveryStatus", "")

    score = 0

    # City name appears in district (strongest signal)
    if city_lower in district or district in city_lower:
        score += 100

    # City name appears in division
    if city_lower in division or division in city_lower:
        score += 60

    # Exact name match
    if name.lower() == city_lower:
        score += 50

    # City name in PO name
    if city_lower in name:
        score += 30

    # Head post office bonus
    if branch == "Head Post Office":
        score += 20

    # Delivery office bonus
    if delivery == "Delivery":
        score += 10

    # If no connection to the city at all — penalise heavily
    if score == 0:
        return -1   # completely unrelated

    return score


async def lookup_pincode_api(city: str):
    """
    Look up pincode for a city using India Post API.
    Returns (pincode, source) or (None, reason).

    Strategy:
    1. Check overrides first (renamed/known-bad cities)
    2. Try multiple spelling variants
    3. Score all results — pick best match
    4. Only return a pincode if we're confident it's the right city
       (score > 0 means city name appears in district/division/name)
    5. If not confident — return None so the system escalates
    """
    city_lower = city.strip().lower()

    # 1. Direct override (renamed cities / known API failures)
    if city_lower in CITY_PINCODE_OVERRIDE:
        pin = CITY_PINCODE_OVERRIDE[city_lower]
        return pin, f"city override table ({city.title()} → {pin})"

    # 2. Resolve alias
    api_base = CITY_ALIASES.get(city_lower, city_lower)
    cache_key = api_base

    if cache_key in _api_cache:
        cached = _api_cache[cache_key]
        if cached:
            return cached[0], cached[1]
        return None, f"'{city.title()}' not found (cached)"

    # 3. Build spelling variants to try
    variants = normalize_city(api_base)

    best_pincode = None
    best_score   = -1
    best_source  = ""
    all_offices  = []

    for variant in variants:
        try:
            url = f"https://api.postalpincode.in/postoffice/{variant}"
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url)
                data = resp.json()

            if (data and data[0].get("Status") == "Success"
                    and data[0].get("PostOffice")):
                for po in data[0]["PostOffice"]:
                    po["_variant"] = variant  # track which variant found this
                    all_offices.append(po)
        except Exception:
            continue

    if not all_offices:
        # API returned nothing — try local fallback
        if city_lower in _LOCAL_PINCODE:
            pin = _LOCAL_PINCODE[city_lower]
            _api_cache[cache_key] = (pin, "local fallback cache")
            return pin, "local fallback cache"
        _api_cache[cache_key] = None
        return None, f"'{city.title()}' not found in India Post API"

    # 4. Score all results and pick the best
    for po in all_offices:
        sc = score_post_office(po, city_lower)
        # Also score against the alias/base name
        if api_base != city_lower:
            sc = max(sc, score_post_office(po, api_base))

        if sc > best_score:
            best_score   = sc
            best_pincode = po["Pincode"]
            best_source  = (
                f"India Post API "
                f"(PO: {po['Name']}, District: {po['District']}, "
                f"State: {po['State']}, score: {sc})"
            )

    # 5. Only trust the result if score > 0 (city name actually appeared somewhere)
    if best_score <= 0 or best_pincode is None:
        # We found results but none are related to the searched city
        # This is the "Tirupathi → Amaragiri Tirupathi in Hassan" problem
        _api_cache[cache_key] = None
        return None, (
            f"India Post API returned results but none match '{city.title()}' "
            f"(best score: {best_score}). Cannot safely determine correct pincode."
        )

    _api_cache[cache_key] = (best_pincode, best_source)
    return best_pincode, best_source


def extract_city_and_parts(address: str):
    """
    Parse the address to extract city name.
    Returns (city, street_part, existing_pincode_or_empty)
    """
    # Remove existing 6-digit pincode
    pin_match = re.search(r'\b\d{6}\b', address)
    existing_pin = pin_match.group() if pin_match else ""
    without_pin = re.sub(r'\b\d{6}\b', '', address).strip().rstrip(',').strip()

    # Split by comma — last meaningful part is usually city
    parts = [p.strip() for p in without_pin.split(',') if p.strip()]

    if len(parts) >= 2:
        # Last part is the city candidate
        city = parts[-1].strip()
        street = ', '.join(parts[:-1])
        return city, street, existing_pin

    if len(parts) == 1:
        # Only one part — try to extract city as last word(s)
        words = parts[0].split()
        if len(words) >= 2:
            city = words[-1]
            street = ' '.join(words[:-1])
            return city, street, existing_pin

    return None, address, existing_pin


async def execute(failure: DetectedFailure, order_data: dict) -> Resolution:
    """
    One-shot address enrichment:
    1. Extract city from address
    2. Look up correct pincode via India Post API
    3. Resubmit to provisioning ONCE with the corrected address
    4. If still rejected → escalate (never loop)
    """
    original_address = order_data.get("address", "")

    # Extract city
    city, street_part, old_pin = extract_city_and_parts(original_address)

    if not city:
        return Resolution(
            order_id=failure.order_id,
            action=ResolutionAction.ESCALATE,
            description=(
                f"Cannot enrich address — no city name found.\n"
                f"  Original: '{original_address}'\n"
                f"  ACTION REQUIRED: Provide a valid address with a city name."
            ),
            auto_applied=False,
            result="no_city — escalated"
        )

    # Look up pincode
    correct_pin, source = await lookup_pincode_api(city)

    if not correct_pin:
        return Resolution(
            order_id=failure.order_id,
            action=ResolutionAction.ESCALATE,
            description=(
                f"Address enrichment failed — {source}.\n"
                f"  Original : '{original_address}'\n"
                f"  City     : '{city}'\n"
                f"  ACTION REQUIRED: Manually verify and correct the pincode."
            ),
            auto_applied=False,
            result="lookup_failed — escalated"
        )

    # Build corrected address
    corrected = f"{street_part}, {city}, {correct_pin}"

    enriched_order = {**order_data, "address": corrected}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{SERVICE_URLS['provisioning']}/activate",
                json=enriched_order,
                headers={"X-Resubmit": "1", "X-Original-Order": failure.order_id},
            )
            data = resp.json()

        failed, _ = response_failed(resp.status_code, data)
        success = not failed and data.get("status") == "ok"

        if success:
            return Resolution(
                order_id=failure.order_id,
                action=ResolutionAction.ENRICH_RESUBMIT,
                description=(
                    f"Pincode corrected via {source}.\n"
                    f"  Original : '{original_address}'\n"
                    f"  Corrected: '{corrected}'\n"
                    f"  Old pin  : {old_pin or 'missing'} → New pin: {correct_pin}\n"
                    f"  Resubmitted to provisioning — SUCCESS ✓"
                ),
                auto_applied=True,
                success=True,
                result="success"
            )
        else:
            reason = data.get("reason", str(data))
            return Resolution(
                order_id=failure.order_id,
                action=ResolutionAction.ESCALATE,
                description=(
                    f"Pincode corrected but provisioning still rejected.\n"
                    f"  Original : '{original_address}'\n"
                    f"  Corrected: '{corrected}' (via {source})\n"
                    f"  Rejection: {reason}\n"
                    f"  ACTION REQUIRED: Manually verify the full address."
                ),
                auto_applied=True,
                success=False,
                result="enrichment_failed — escalated"
            )

    except Exception as e:
        return Resolution(
            order_id=failure.order_id,
            action=ResolutionAction.ESCALATE,
            description=(
                f"Enrichment exception: {e}\n"
                f"  Original: '{original_address}'\n"
                f"  Escalating to operator."
            ),
            auto_applied=False,
            result="error — escalated"
        )
