# sentinel/api/app.py
# The Sentinel HTTP service: wires the routes to the pipeline and starts the
# background stage watcher. Business logic lives in sentinel/pipeline.py.

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sentinel import llm, notify, storage
from sentinel.api.routes import dashboard, operator, telemetry
from sentinel.config import ALLOWED_ORIGINS, operator_key
from sentinel.pipeline import restore_from_storage, watch_loop


@asynccontextmanager
async def lifespan(app: FastAPI):
    operator_key()                    # make sure a key exists before anyone can act
    restore_from_storage()
    notify.restore()
    storage.audit("sentinel", "started", llm=llm.status().get("provider") or "rules")
    tasks = [asyncio.create_task(watch_loop()), asyncio.create_task(notify.expiry_loop())]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="OrderFlow Sentinel", version="2.1.0", lifespan=lifespan)
# Only the dashboard may call Sentinel from a browser; other sites are refused.
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type", "X-Operator-Key"])
app.include_router(telemetry.router)
app.include_router(dashboard.router)
app.include_router(operator.router)
