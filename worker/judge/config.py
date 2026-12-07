"""Settings, read once from environment variables."""
import os
from pathlib import Path

DATABASE_URL = os.environ.get("OJ_DATABASE_URL", "postgresql+psycopg://oj:oj@localhost/oj")
REDIS_URL = os.environ.get("OJ_REDIS_URL", "redis://localhost:6379/0")

# isolate | isolate-nocg | local (local = no isolation, dev only)
SANDBOX = os.environ.get("OJ_SANDBOX", "isolate-nocg")
PROBLEMS_DIR = Path(os.environ.get(
    "OJ_PROBLEMS_DIR", Path(__file__).resolve().parents[2] / "problems"))

MAX_SOURCE_BYTES = 64 * 1024
MAX_ATTEMPTS = 3          # judge a submission at most this many times before IE
RECLAIM_IDLE_MS = 60_000  # a job silent this long is assumed lost (worker died)

if SANDBOX not in ("isolate", "isolate-nocg", "local"):
    raise RuntimeError(f"OJ_SANDBOX must be isolate, isolate-nocg or local, not {SANDBOX!r}")
