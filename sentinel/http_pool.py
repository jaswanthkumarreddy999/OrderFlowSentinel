# sentinel/http_pool.py
# One shared, keep-alive HTTP connection pool per process. Opening a new
# connection for every call is slow under load and, on Windows especially, a
# burst of thousands of orders can run the machine out of local ports (each
# closed connection holds its port for a couple of minutes). Used as a drop-in
# for `httpx.AsyncClient(timeout=...)` in an `async with` block.

from typing import Optional

import httpx

_client: Optional[httpx.AsyncClient] = None


def shared() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(limits=httpx.Limits(max_connections=None,
                                                        max_keepalive_connections=200))
    return _client


class pooled:
    """`async with pooled(timeout=5.0) as client: await client.post(...)`, on the shared pool."""

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout

    async def __aenter__(self) -> "pooled":
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def post(self, url: str, **kw) -> httpx.Response:
        kw.setdefault("timeout", self.timeout)
        return await shared().post(url, **kw)

    async def get(self, url: str, **kw) -> httpx.Response:
        kw.setdefault("timeout", self.timeout)
        return await shared().get(url, **kw)
