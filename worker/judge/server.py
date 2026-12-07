"""The HTTP API.

    uvicorn judge.server:app --port 8000

The API never runs user code. POST /submissions saves the code and queues
its id in Redis; a worker (python3 -m judge.worker) judges it and streams
progress back through Redis to /ws.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import config, jobs
from .api import auth, problems, submissions, ws
from .api.deps import redis_client


@asynccontextmanager
async def lifespan(_app: FastAPI):
    jobs.ensure_group(redis_client)            # create the queue on first start
    relay = asyncio.create_task(ws.hub.run())  # Redis events -> WebSockets
    yield
    relay.cancel()


app = FastAPI(title="Easy Judge", version="0.3", lifespan=lifespan)

# Lets the React dev server (another port = another "origin") call the API.
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS,
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

app.include_router(auth.router)
app.include_router(problems.router)
app.include_router(submissions.router)
app.include_router(ws.router)


@app.get("/health", tags=["meta"])
def health():
    group = next(g for g in redis_client.xinfo_groups(jobs.STREAM) if g["name"] == jobs.GROUP)
    # Each running worker refreshes a key that expires after a few seconds.
    workers = sorted(k.split(":")[-1] for k in redis_client.scan_iter(f"{jobs.HEARTBEAT}:*"))
    return {"status": "ok",
            "waiting": group.get("lag"),        # queued, not yet picked up (Redis 7+)
            "in_progress": group["pending"],    # picked up by a worker, not finished
            "workers": len(workers),
            "worker_names": workers}
