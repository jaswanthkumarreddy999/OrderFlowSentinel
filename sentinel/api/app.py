# sentinel/api/app.py
# The Sentinel HTTP service: wires the routes to the pipeline and starts the
# background stage watcher. Business logic lives in sentinel/pipeline.py.

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sentinel import llm, storage
from sentinel.api.routes import dashboard, operator, telemetry
from sentinel.pipeline import restore_from_storage, watch_loop


@asynccontextmanager
async def lifespan(app: FastAPI):
    restore_from_storage()
    storage.audit("sentinel", "started", llm=llm.status().get("provider") or "rules")
    task = asyncio.create_task(watch_loop())
    yield
    task.cancel()


app = FastAPI(title="OrderFlow Sentinel", version="2.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(telemetry.router)
app.include_router(dashboard.router)
app.include_router(operator.router)
