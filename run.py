"""
run.py — Single-command launcher for OrderFlow Sentinel.

    py run.py                 install anything missing, start everything, open the dashboard
    py run.py --no-browser    same, without opening the browser

Starts Sentinel, the simulated pipeline, the fault injector and the
dashboard in one terminal. Stop with Ctrl+C.
"""
import importlib.util
import subprocess
import sys
import time
import signal
import os
import threading
import webbrowser

BASE = os.path.dirname(os.path.abspath(__file__))
DASHBOARD_URL = "http://localhost:3000"
# Listen on this machine only, so nobody else on the network can reach the
# dashboard or the APIs. Docker sets OFS_HOST=0.0.0.0 to publish the ports.
HOST = os.environ.get("OFS_HOST", "127.0.0.1")
REQUIRED = ["fastapi", "uvicorn", "httpx", "pydantic"]


def ensure_dependencies():
    """First run on a new machine: install the project's dependencies automatically."""
    missing = [m for m in REQUIRED if importlib.util.find_spec(m) is None]
    if not missing:
        return
    print(f"  Installing missing dependencies ({', '.join(missing)}) — first run only...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "-e", BASE])

SERVICES = [
    ("Sentinel Core",    9000, "sentinel.api:app"),
    ("API Gateway",      8001, "simulator.services.api_gateway:app"),
    ("OMS",              8002, "simulator.services.oms_service:app"),
    ("Inventory",        8003, "simulator.services.inventory_service:app"),
    ("Inventory (fallback)", 8013, "simulator.services.inventory_service:app"),
    ("Payment",          8004, "simulator.services.payment_service:app"),
    ("Provisioning",     8005, "simulator.services.provisioning_service:app"),
    ("Notification",     8006, "simulator.services.notification_service:app"),
    ("Fault Injector",   8010, "simulator.fault_injector:app"),
]

COLORS = {
    "Sentinel Core":    "\033[94m",   # blue
    "API Gateway":      "\033[96m",   # cyan
    "OMS":              "\033[92m",   # green
    "Inventory":        "\033[93m",   # yellow
    "Payment":          "\033[91m",   # red
    "Provisioning":     "\033[95m",   # magenta
    "Notification":     "\033[36m",   # teal
    "Fault Injector":   "\033[90m",   # grey
    "Dashboard":        "\033[97m",   # white
    "SYSTEM":           "\033[97m",
}
RESET = "\033[0m"


def log(name, msg):
    col = COLORS.get(name, "\033[0m")
    print(f"{col}[{name:20s}]{RESET} {msg}")


def stream_output(proc, name):
    """Read a process stdout/stderr and print with service label."""
    for line in iter(proc.stdout.readline, b""):
        text = line.decode("utf-8", errors="replace").rstrip()
        if text and not text.startswith("INFO:     127.0.0.1"):
            log(name, text)


processes = []


def start_service(name, port, module):
    cmd = [sys.executable, "-m", "uvicorn", module,
           "--host", HOST, "--port", str(port)]
    env = dict(os.environ)
    if "fallback" in name.lower():
        env["INVENTORY_INSTANCE"] = "fallback"
    proc = subprocess.Popen(
        cmd,
        cwd=BASE,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    t = threading.Thread(target=stream_output, args=(proc, name), daemon=True)
    t.start()
    return proc


def start_dashboard():
    cmd = [sys.executable, "-m", "http.server", "3000", "--bind", HOST, "--directory", "dashboard"]
    proc = subprocess.Popen(
        cmd,
        cwd=BASE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    t = threading.Thread(target=stream_output, args=(proc, "Dashboard"), daemon=True)
    t.start()
    return proc


def shutdown(sig, frame):
    log("SYSTEM", "Shutting down all services...")
    for p in processes:
        p.terminate()
    log("SYSTEM", "All services stopped. Goodbye.")
    sys.exit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGINT,  shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    ensure_dependencies()

    print()
    print("\033[94m" + "="*55 + RESET)
    print("\033[94m   OrderFlow Sentinel — Starting All Services\033[0m")
    print("\033[94m" + "="*55 + RESET)
    print()

    # Start all services
    for name, port, module in SERVICES:
        log("SYSTEM", f"Starting {name} on port {port}...")
        proc = start_service(name, port, module)
        processes.append(proc)
        time.sleep(0.3)

    # Start dashboard
    log("SYSTEM", "Starting Dashboard server on port 3000...")
    processes.append(start_dashboard())

    time.sleep(4)

    # Health check
    import urllib.request
    print()
    log("SYSTEM", "Health checking all services...")
    all_ok = True
    for name, port, _ in SERVICES:
        try:
            url = f"http://localhost:{port}/health"
            if port == 8010:
                url = f"http://localhost:{port}/scenarios"
            urllib.request.urlopen(url, timeout=3)
            log(name, f"\033[92m✓ UP  ::{port}\033[0m")
        except Exception:
            log(name, f"\033[91m✗ NOT READY ::{port}\033[0m")
            all_ok = False
    try:
        urllib.request.urlopen("http://localhost:3000", timeout=2)
        log("Dashboard", "\033[92m✓ UP  ::3000\033[0m")
    except Exception:
        log("Dashboard", "\033[91m✗ NOT READY ::3000\033[0m")

    print()
    if all_ok:
        print("\033[92m" + "="*55 + RESET)
        print("\033[92m   ALL SERVICES RUNNING\033[0m")
        print(f"\033[92m   Dashboard → {DASHBOARD_URL}\033[0m")
        print("\033[92m   Sentinel  → http://localhost:9000/docs\033[0m")
        print("\033[92m" + "="*55 + RESET)
    else:
        print("\033[93m   Some services still starting — check above\033[0m")

    if "--no-browser" not in sys.argv:
        webbrowser.open(DASHBOARD_URL)

    try:
        sys.path.insert(0, BASE)
        from sentinel.config import operator_key
        print(f"\n   Operator key (the dashboard asks for it once): {operator_key()}")
    except Exception:
        pass
    print("\n   Press Ctrl+C to stop everything\n")

    # Keep running
    while True:
        time.sleep(1)
