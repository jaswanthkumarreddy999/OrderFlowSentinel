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

# Order generation rate (seconds between new orders)
ORDER_INTERVAL = 2
