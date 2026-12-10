# simulator/config.py
# Central configuration for all simulated services

SERVICE_PORTS = {
    "api_gateway":        8001,
    "oms":                8002,
    "inventory":          8003,
    "payment":            8004,
    "provisioning":       8005,
    "notification":       8006,
    # Secondary inventory instance — Sentinel re-routes rate-limited
    # inventory calls here. Separate process, so it has its own fault state.
    "inventory_fallback": 8013,
}

# 127.0.0.1, not "localhost": on Windows "localhost" tries IPv6 (::1) first,
# which the IPv4-bound services refuse — adding ~0.3s to every call.
SERVICE_URLS = {k: f"http://127.0.0.1:{v}" for k, v in SERVICE_PORTS.items()}

# Services that receive injected faults / report ground truth
FAULTABLE_SERVICES = ["oms", "inventory", "payment", "provisioning", "notification"]

# Sentinel core API
SENTINEL_URL = "http://127.0.0.1:9000"

# Fault injector
INJECTOR_URL = "http://127.0.0.1:8010"

# SLA thresholds (seconds) — how long each stage's OWN processing may take
# (time spent waiting on downstream services is excluded)
SLA_THRESHOLDS = {
    "oms":          5,
    "inventory":    8,
    "payment":      8,
    "provisioning": 8,
    "notification": 5,
}


def idempotency_key(order_id: str, service: str) -> str:
    """
    The Idempotency-Key for an order's call to a service.

    It is derived from the order, not generated per attempt, so the pipeline's
    first call and every recovery retry (from any path: direct retry, token
    refresh, or a re-run of the upstream chain) carry the SAME key. That is
    what lets a service recognise a repeat and avoid, e.g., charging twice
    when the first charge succeeded but its response was lost.
    """
    return f"idem-{order_id}-{service}"


# Order generation rate (seconds between new orders)
ORDER_INTERVAL = 2

# The product catalogue's prices (₹). The gateway puts the order's value on its
# first telemetry event, as a real storefront knows the cart total.
PRODUCT_PRICES = {"PROD_001": 299.99, "PROD_002": 149.99, "PROD_003": 599.99}
