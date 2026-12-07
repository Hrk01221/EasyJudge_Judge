"""Live judging updates over a WebSocket.

    ws://localhost:8000/ws?token=<access token>

Browsers can't set an Authorization header on a WebSocket, so the token goes
in the query string. Each API process runs ONE Redis subscription (Hub.run)
and fans events out to the sockets of the user they belong to, instead of
opening a Redis connection per browser tab.

Server -> client messages:
    {"type": "submission.update", "id": 12, "status": "RUNNING", "test": 3, "test_verdict": "AC"}
    {"type": "submission.final",  "id": 12, "status": "DONE", "verdict": "WA", "time_ms": 15, "memory_kb": 3900}
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict

import redis.asyncio as aioredis
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .. import config, events
from ..security import decode_token

log = logging.getLogger("judge.ws")
router = APIRouter(tags=["live"])


class Hub:
    def __init__(self) -> None:
        self.sockets: dict[int, set[WebSocket]] = defaultdict(set)
        self.ready = asyncio.Event()       # set once subscribed (used by tests)

    def add(self, user_id: int, ws: WebSocket) -> None:
        self.sockets[user_id].add(ws)

    def remove(self, user_id: int, ws: WebSocket) -> None:
        self.sockets[user_id].discard(ws)
        if not self.sockets[user_id]:
            del self.sockets[user_id]

    async def deliver(self, raw: str) -> None:
        try:
            event = json.loads(raw)
            user_id = event.pop("user_id")
        except (ValueError, KeyError):
            return
        for ws in list(self.sockets.get(user_id, ())):
            try:
                await ws.send_json(event)
            except Exception:
                self.remove(user_id, ws)        # closed tab; forget it

    async def run(self) -> None:
        """Forward Redis events forever; reconnect if Redis goes away."""
        while True:
            try:
                r = aioredis.Redis.from_url(config.REDIS_URL, decode_responses=True)
                async with r.pubsub() as ps:
                    await ps.subscribe(events.CHANNEL)
                    self.ready.set()
                    async for msg in ps.listen():
                        if msg["type"] == "message":
                            await self.deliver(msg["data"])
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.ready.clear()
                log.warning("live updates: Redis connection lost (%s), retrying in 3 s", e)
                await asyncio.sleep(3)


hub = Hub()


@router.websocket("/ws")
async def live(ws: WebSocket, token: str = ""):
    user_id = decode_token(token)
    if user_id is None:
        await ws.close(code=4401, reason="invalid or expired token")
        return
    await ws.accept()
    hub.add(user_id, ws)
    try:
        while True:
            await ws.receive_text()     # we don't expect messages; this waits for disconnect
    except WebSocketDisconnect:
        pass
    finally:
        hub.remove(user_id, ws)
