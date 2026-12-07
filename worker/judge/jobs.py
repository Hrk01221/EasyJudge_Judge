"""The judge queue: a Redis Stream read by a consumer group.

Why a stream and not a plain list: a message read by a worker stays
"pending" until the worker acknowledges it (XACK). If the worker dies
mid-judge, the message is still there and another worker can claim it
(XAUTOCLAIM). A plain list would lose the job.
"""
from __future__ import annotations

import redis

from . import config

STREAM = "judge:submissions"
GROUP = "workers"
HEARTBEAT = "judge:alive"           # judge:alive:<worker name>, expires if not refreshed
HEARTBEAT_TTL_S = 10


def heartbeat(r: redis.Redis, consumer: str) -> None:
    r.set(f"{HEARTBEAT}:{consumer}", 1, ex=HEARTBEAT_TTL_S)


def connect() -> redis.Redis:
    return redis.Redis.from_url(config.REDIS_URL, decode_responses=True)


def ensure_group(r: redis.Redis) -> None:
    """Create the stream and consumer group if they don't exist yet."""
    try:
        r.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    except redis.ResponseError as e:
        if "BUSYGROUP" not in str(e):   # group already exists: fine
            raise


def enqueue(r: redis.Redis, submission_id: int) -> str:
    # maxlen trims old, already-acked entries so the stream doesn't grow forever
    return r.xadd(STREAM, {"id": submission_id}, maxlen=100_000, approximate=True)
