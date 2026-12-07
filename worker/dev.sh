#!/usr/bin/env bash
# Start everything for local development in one terminal:
#   PostgreSQL + Redis (if not running), the API, and N judge workers.
#
#   ./dev.sh            # 1 worker
#   ./dev.sh 2          # 2 workers
#   PORT=8001 ./dev.sh  # different API port
#
# Ctrl+C stops the API and workers (the databases keep running).
set -euo pipefail

WORKERS="${1:-1}"
PORT="${PORT:-8000}"
cd "$(dirname "$0")"

say() { printf '\033[1;34m[dev]\033[0m %s\n' "$*"; }

# --- databases ---------------------------------------------------------------
if ! pg_isready -q -h localhost 2>/dev/null; then
    say "starting PostgreSQL (may ask for your sudo password)"
    sudo service postgresql start >/dev/null
fi
if ! redis-cli ping >/dev/null 2>&1; then
    say "starting Redis"
    sudo service redis-server start >/dev/null
fi
for _ in $(seq 20); do
    pg_isready -q -h localhost && redis-cli ping >/dev/null 2>&1 && break
    sleep 0.5
done
pg_isready -q -h localhost || { say "PostgreSQL did not start"; exit 1; }
redis-cli ping >/dev/null 2>&1 || { say "Redis did not start"; exit 1; }

# --- python env --------------------------------------------------------------
if [[ ! -d .venv ]]; then
    say "no .venv here. Run: python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
    exit 1
fi
# shellcheck disable=SC1091
source .venv/bin/activate
[[ -f .env ]] || say "warning: no .env file (cp .env.example .env and set OJ_SECRET_KEY)"

say "applying database migrations"
alembic upgrade head 2>&1 | grep -v "^INFO" || true

# --- processes -----------------------------------------------------------------
pids=()
cleanup() {
    trap - INT TERM EXIT
    say "stopping (workers finish their current submission first)"
    kill -TERM "${pids[@]}" 2>/dev/null || true
    wait "${pids[@]}" 2>/dev/null || true
    say "stopped"
}
trap cleanup INT TERM EXIT

# Prefix each line of output with a coloured tag so the logs stay readable.
tag() { local t="$1" c="$2"; sed -u "s/^/$(printf '\033[%sm%-8s\033[0m ' "$c" "$t")/"; }

uvicorn judge.server:app --port "$PORT" 2>&1 | tag api "1;32" &
pids+=($!)
for ((i = 0; i < WORKERS; i++)); do
    python3 -m judge.worker --box-id "$i" 2>&1 | tag "worker$i" "1;35" &
    pids+=($!)
done

sleep 2
say "API:    http://localhost:$PORT/docs"
say "health: http://localhost:$PORT/health"
say "submit: python3 submit.py ../problems/aplusb/solutions/ac.cpp aplusb   (in another terminal)"
say "Ctrl+C to stop"
wait
