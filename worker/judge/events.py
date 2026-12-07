"""Live judging events: workers PUBLISH to Redis, the API relays to WebSockets.

Every event carries user_id so the API only forwards it to that user.
Pub/Sub is fire-and-forget: if nobody listens, the event is dropped. That
is fine here, because the database always has the final state and clients
can fetch it with GET /submissions/{id}.
"""
from __future__ import annotations

import json

import redis

CHANNEL = "judge:events"


def publish(r: redis.Redis, user_id: int, event: dict) -> None:
    try:
        r.publish(CHANNEL, json.dumps({"user_id": user_id, **event}))
    except redis.RedisError:
        pass    # live updates are best-effort; never fail a judge over them
