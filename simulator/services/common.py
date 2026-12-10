# simulator/services/common.py
# Shared plumbing for every simulated service:
#   - telemetry emission to Sentinel
#   - fault state (type + firing rate, so faults can be persistent or transient)
#   - ground-truth log of every failure the service ACTUALLY produced
#
# The ground-truth log is what the evaluation harness scores Sentinel against.
# It is recorded by the service itself, independently of Sentinel's detection
# logic, so detection precision/recall can be measured honestly.

import asyncio
import contextvars
import random
import secrets
import time
from typing import Optional
import httpx
from fastapi import APIRouter, Request

from simulator.config import SENTINEL_URL, SLA_THRESHOLDS


# Telemetry is shipped the way log shippers do it: the service puts each event on
# a queue and carries on (the order never waits for its monitor), and one worker
# sends whatever has queued up as a single batch. When traffic is light a batch is
# one event, sent at once; under a burst of orders hundreds go in one request
# instead of hundreds of requests. Events leave in the order they happened.
BATCH_MAX = 500
_queue: Optional[asyncio.Queue] = None
_worker: Optional[asyncio.Task] = None
_client: Optional[httpx.AsyncClient] = None


async def _post_batch(events: list):
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=30.0)
    for attempt in range(3):          # a dropped event is a failure Sentinel never sees
        try:
            r = await _client.post(f"{SENTINEL_URL}/telemetry/events", json={"events": events})
            if r.status_code < 500:
                return
        except Exception:
            pass
        await asyncio.sleep(0.2 * (attempt + 1))


async def _ship():
    while True:
        batch = [await _queue.get()]
        while len(batch) < BATCH_MAX and not _queue.empty():
            batch.append(_queue.get_nowait())
        try:
            await _post_batch(batch)
        except Exception:
            pass                      # never let the shipper die


async def emit_event(event: dict):
    """Queue a telemetry event for Sentinel. Never blocks, never crashes the service."""
    global _queue, _worker
    if _queue is None:
        _queue = asyncio.Queue()
    if _worker is None or _worker.done():
        _worker = asyncio.create_task(_ship())
    _queue.put_nowait(event)


# ── Shared keep-alive connections for calls between services ─────────────────
# A new connection per call is slow under load and can run Windows out of local
# ports during a burst of thousands of orders. Drop-in for httpx.AsyncClient(timeout=...).
_pool: Optional[httpx.AsyncClient] = None


class pooled:
    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout

    async def __aenter__(self) -> "pooled":
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def post(self, url: str, **kw) -> httpx.Response:
        global _pool
        if _pool is None or _pool.is_closed:
            _pool = httpx.AsyncClient(limits=httpx.Limits(max_connections=None,
                                                          max_keepalive_connections=200))
        kw.setdefault("timeout", self.timeout)
        return await _pool.post(url, **kw)


async def stage_started(service: str, order_id: str, request: Optional[Request] = None,
                        start: Optional[float] = None):
    """
    Tell Sentinel a stage has STARTED. With start + completion events Sentinel
    can see orders that are stuck mid-stage (not just slow ones that finished)
    and learn each stage's normal processing time.
    """
    started = start or time.time()
    extra = {"recovery_attempt": is_recovery_attempt(request)}
    upstream = _upstream(request)
    if upstream:                       # trace context: which stage handed the order on, and when
        extra.update(upstream=upstream[0], upstream_started=upstream[1])
    await emit_event({
        "order_id": order_id, "service": service, "event": "stage_started",
        "timestamp": started, "extra": extra,
    })
    _check_handoff(service, order_id, request, started)


def _upstream(request: Optional[Request]) -> Optional[tuple]:
    """(service, started_at) of the stage that called this one, from the hand-off headers."""
    if request is None or not request.headers.get("X-Stage-Service"):
        return None
    try:
        return request.headers["X-Stage-Service"], float(request.headers.get("X-Stage-Started", ""))
    except ValueError:
        return None


# ── Slow hand-offs (ground truth) ────────────────────────────────────────────
# An order is "stuck at a stage" until the next stage picks it up. Under heavy
# load that can take longer than the stage's limit even with no fault injected:
# the order really is late. Each service tells the next one when its own stage
# started; the next one logs the hand-off in its ground truth if it came after
# the previous stage's limit, so the evaluation counts that slowness as real.
def handoff_headers(service: str, started: float) -> dict:
    return {"X-Stage-Service": service, "X-Stage-Started": f"{started:.6f}"}


def _check_handoff(service: str, order_id: str, request: Optional[Request], started: float):
    up = _upstream(request)
    if up is None:
        return
    upstream, upstream_start = up
    sla = SLA_THRESHOLDS.get(upstream)
    log = _TRUTH_LOGS.get(service)
    if not sla or log is None or started - upstream_start < sla:
        return
    log.record(order_id, "delay", request, onset=upstream_start + sla, injected=False,
               service=upstream,
               reason=(f"the order waited {started - upstream_start:.1f}s to move on from "
                       f"{upstream} (limit {sla}s)"))


# ── Simulated auth: a service-to-service access token ────────────────────────
# When the "401" fault is injected, a service only accepts calls that carry the
# current token. Normal pipeline calls don't, so they fail with 401 — the way
# an expired token would. Sentinel's token_refresh action fetches a fresh token
# from /auth/token and retries with it.
ACCESS_TOKEN = "tok-" + secrets.token_hex(8)


def has_valid_token(request: Optional[Request]) -> bool:
    if request is None:
        return False
    return request.headers.get("Authorization", "") == f"Bearer {ACCESS_TOKEN}"


def is_recovery_attempt(request: Optional[Request]) -> bool:
    """True when the call was made by Sentinel's recovery (retry / reroute / resubmit)."""
    if request is None:
        return False
    h = request.headers
    return bool(h.get("X-Retry-Attempt") or h.get("X-Resubmit"))


# Whether the request being handled right now is one of Sentinel's recovery
# attempts. Set per request by mark_recovery_requests(); read by FaultState so
# a "transient" fault can hit the first attempt only, like a real blip.
_IS_RECOVERY = contextvars.ContextVar("is_recovery", default=False)


def mark_recovery_requests(app):
    """Install on a service app so transient faults know which calls are recovery attempts."""
    @app.middleware("http")
    async def _mark(request, call_next):
        token = _IS_RECOVERY.set(is_recovery_attempt(request))
        try:
            return await call_next(request)
        finally:
            _IS_RECOVERY.reset(token)


class FaultState:
    """
    Injected fault for one service.
      type      : None | "500" | "503" | "504" | "429" | "delay" | "address_reject" | "credit" ...
      rate      : probability (0–1) that the fault fires on a given request.
                  1.0 = persistent outage, <1.0 = flaky backend.
      transient : True = a one-off blip — the fault hits original requests only,
                  so Sentinel's recovery attempt gets through (used by the
                  scenario walkthroughs so a live demo always shows recovery).
    """

    def __init__(self):
        self.type: Optional[str] = None
        self.rate: float = 1.0
        self.transient: bool = False
        self._rng = random.Random()

    def set(self, payload: dict):
        self.type = payload.get("type")
        rate = payload.get("rate", 1.0)
        self.rate = 1.0 if rate is None else max(0.0, min(1.0, float(rate)))
        self.transient = bool(payload.get("transient", False))
        if payload.get("seed") is not None:
            self._rng.seed(payload["seed"])

    def fires(self, fault_type: str) -> bool:
        """Should the given fault fire for this request?"""
        if self.type != fault_type:
            return False
        if self.transient and _IS_RECOVERY.get():
            return False
        return self.rate >= 1.0 or self._rng.random() < self.rate

    def as_dict(self) -> dict:
        return {"type": self.type, "rate": self.rate, "transient": self.transient}


_TRUTH_LOGS: dict = {}        # service → its ground-truth log (one per process)


class TruthLog:
    """Bounded log of failures this service really produced (ground truth)."""

    def __init__(self, service: str, limit: int = 20000):
        self.service = service
        self.limit = limit
        self.entries: list = []
        _TRUTH_LOGS[service] = self

    def record(self, order_id: str, kind: str, request: Optional[Request] = None,
               code: Optional[int] = None, reason: str = "",
               onset: Optional[float] = None, injected: bool = True,
               service: Optional[str] = None):
        """
        kind    : "api_error" | "rejection" | "delay"
        onset   : when the failure actually began (for delays: when the SLA was crossed)
        injected: True if caused by the fault injector, False if a natural failure
        """
        self.entries.append({
            "order_id": order_id,
            "service":  service or self.service,
            "kind":     kind,
            "code":     code,
            "reason":   reason,
            "onset":    onset if onset is not None else time.time(),
            "recovery_attempt": is_recovery_attempt(request),
            "injected": injected,
        })
        if len(self.entries) > self.limit:
            self.entries = self.entries[-self.limit:]


def make_router(service: str, fault: FaultState, truth: TruthLog,
                on_clear=None) -> APIRouter:
    """
    Standard /health, /fault and /truth endpoints shared by all services.
    on_clear: optional callback run on /truth/clear, for other per-run
              records a service keeps (e.g. the payment ledger).
    """
    router = APIRouter()

    @router.get("/health")
    async def health():
        return {"service": service, "status": "ok", "fault": fault.as_dict()}

    @router.post("/fault")
    async def set_fault(payload: dict):
        fault.set(payload)
        return {"service": service, "fault_set": fault.as_dict()}

    @router.post("/auth/token")
    async def issue_token():
        """Simulated identity provider: issue a fresh service access token."""
        return {"access_token": ACCESS_TOKEN, "token_type": "Bearer", "expires_in": 3600}

    @router.get("/truth")
    async def get_truth():
        return {"service": service, "entries": truth.entries}

    @router.post("/truth/clear")
    async def clear_truth():
        truth.entries.clear()
        if on_clear:
            on_clear()
        return {"service": service, "cleared": True}

    return router
