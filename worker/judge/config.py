"""Settings, read once from environment variables."""
import os
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # the oj/ folder


def _load_env_file(path: Path) -> None:
    """Read KEY=VALUE lines from worker/.env. Real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(ROOT / "worker" / ".env")

DATABASE_URL = os.environ.get("OJ_DATABASE_URL", "postgresql+psycopg://oj:oj@localhost/oj")
REDIS_URL = os.environ.get("OJ_REDIS_URL", "redis://localhost:6379/0")

# Uploaded test data lives here: DATA_DIR/tests/<sha256>/1.in, 1.ans, ...
DATA_DIR = Path(os.environ.get("OJ_DATA_DIR", ROOT / "data"))

# isolate | isolate-nocg | local (local = no isolation, dev only)
SANDBOX = os.environ.get("OJ_SANDBOX", "isolate-nocg")
if SANDBOX not in ("isolate", "isolate-nocg", "local"):
    raise RuntimeError(f"OJ_SANDBOX must be isolate, isolate-nocg or local, not {SANDBOX!r}")

# Auth. Set OJ_SECRET_KEY to a long random string on any real server:
#   python3 -c "import secrets; print(secrets.token_urlsafe(48))"
SECRET_KEY = os.environ.get("OJ_SECRET_KEY", "")
if not SECRET_KEY:
    SECRET_KEY = "dev-only-insecure-secret-change-me-0123456789"
    warnings.warn("OJ_SECRET_KEY is not set; using an insecure development key", stacklevel=1)
TOKEN_TTL_HOURS = int(os.environ.get("OJ_TOKEN_TTL_HOURS", "24"))

# Frontend origins allowed to call the API from a browser (comma-separated).
CORS_ORIGINS = [o.strip() for o in os.environ.get(
    "OJ_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()]

MAX_SOURCE_BYTES = 64 * 1024
SUBMIT_COOLDOWN_S = int(os.environ.get("OJ_SUBMIT_COOLDOWN_S", "5"))  # per user
MAX_ATTEMPTS = 3          # judge a submission at most this many times before IE
RECLAIM_IDLE_MS = 60_000  # a job silent this long is assumed lost (worker died)

MAX_TESTS_ZIP_BYTES = 50 * 1024 * 1024        # upload size
MAX_TESTS_TOTAL_BYTES = 256 * 1024 * 1024     # unpacked size (zip-bomb guard)
