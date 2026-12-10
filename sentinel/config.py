# sentinel/config.py
# Sentinel's own settings — everything it needs to know about the order
# pipeline it watches. Sentinel never imports the simulator: pointed at a
# real pipeline, only these values change.
#
# Every service address can be overridden with an environment variable:
#   OFS_URL_<SERVICE>   e.g. OFS_URL_PAYMENT=https://payments.internal:8443
# Defaults match the local simulated pipeline started by run.py.

import os
import secrets
from pathlib import Path

_DEFAULT_PORTS = {
    "api_gateway":        8001,
    "oms":                8002,
    "inventory":          8003,
    "payment":            8004,
    "provisioning":       8005,
    "notification":       8006,
    # A second inventory instance / warehouse Sentinel may reroute to or
    # source stock from
    "inventory_fallback": 8013,
}

# 127.0.0.1, not "localhost": on Windows "localhost" tries IPv6 (::1) first,
# which IPv4-bound services refuse — adding ~0.3 s to every call.
SERVICE_URLS = {
    name: os.environ.get(f"OFS_URL_{name.upper()}", f"http://127.0.0.1:{port}")
    for name, port in _DEFAULT_PORTS.items()
}

# How long each stage's OWN processing may take, in seconds (time spent
# waiting on downstream services excluded). Agreed with each service owner.
SLA_THRESHOLDS = {
    "oms":          5,
    "inventory":    8,
    "payment":      8,
    "provisioning": 8,
    "notification": 5,
}

# Operator key for human-in-the-loop actions (answering YES/NO, approve / resolve /
# reject, reset, delete). Always required. Set SENTINEL_OPERATOR_KEY to choose it;
# otherwise Sentinel makes a random one on first start and keeps it in
# data/operator_key (never committed), and run.py prints it. The dashboard asks
# for it once per browser.
OPERATOR_KEY_FILE = Path(os.environ.get(
    "SENTINEL_OPERATOR_KEY_FILE",
    Path(__file__).resolve().parent.parent / "data" / "operator_key"))
_operator_key = None


def operator_key() -> str:
    """The key every operator action must carry (X-Operator-Key header)."""
    global _operator_key
    if _operator_key:
        return _operator_key
    key = os.environ.get("SENTINEL_OPERATOR_KEY", "").strip()
    if not key:
        try:
            key = OPERATOR_KEY_FILE.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            key = ""
        if not key:
            key = secrets.token_urlsafe(12)
            OPERATOR_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
            OPERATOR_KEY_FILE.write_text(key + "\n", encoding="utf-8")
    _operator_key = key
    return key


# Which web pages may call Sentinel from a browser (CORS). Only the dashboard;
# add a hosted dashboard's address with SENTINEL_ALLOWED_ORIGINS (comma-separated).
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get(
    "SENTINEL_ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
    if o.strip()]


def idempotency_key(order_id: str, service: str) -> str:
    """
    The Idempotency-Key for an order's call to a service.

    A contract with the services: derived from the order, not generated per
    attempt, so the pipeline's first call and every recovery retry carry the
    SAME key and a service can recognise a repeat (e.g. never charge twice).
    The simulator builds keys the same way; a test checks the two agree.
    """
    return f"idem-{order_id}-{service}"
