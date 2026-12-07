"""Judge worker: pulls submission IDs from Redis, judges them, saves verdicts.

    python3 -m judge.worker --box-id 0
    python3 -m judge.worker --box-id 1     # a second worker, in another terminal

Each worker judges one submission at a time in its own isolate box, so run
one worker per CPU core you want to use, each with a different --box-id.

Crash safety: a job stays "pending" in Redis until the worker ACKs it after
saving the verdict. If a worker dies mid-judge, another worker reclaims the
job once it has been idle for RECLAIM_IDLE_MS (see reclaim()).
"""
from __future__ import annotations

import argparse
import logging
import signal
import time
from datetime import datetime, timezone
from functools import partial

import redis

from . import config, events, jobs
from .db import DONE, QUEUED, RUNNING, Session, Submission
from .languages import LANGUAGES
from .runner import judge
from .sandbox import IsolateSandbox, LocalSandbox
from .testsets import tests_dir

log = logging.getLogger("judge.worker")


def sandbox_factory(box_id: int, sandbox: str):
    if sandbox == "local":
        return LocalSandbox
    return partial(IsolateSandbox, box_id=box_id, cgroups=sandbox == "isolate")


def finish(sub: Submission, verdict: str, *, compile_output: str = "", tests=None,
           time_ms: int = 0, memory_kb: int = 0) -> None:
    sub.status = DONE
    sub.verdict = verdict
    sub.compile_output = compile_output
    sub.tests = tests or []
    sub.time_ms = time_ms
    sub.memory_kb = memory_kb
    sub.judged_at = datetime.now(timezone.utc)


def handle(r: redis.Redis, msg_id: str, submission_id: int, consumer: str, factory) -> None:
    """Judge one submission. ACKs the message unless it should be retried."""
    with Session() as s:
        sub = s.get(Submission, submission_id)
        if sub is None or sub.status == DONE:
            # Unknown id, or already judged (e.g. a duplicate message): nothing to do.
            r.xack(jobs.STREAM, jobs.GROUP, msg_id)
            return
        if sub.attempts >= config.MAX_ATTEMPTS:
            finish(sub, "IE", compile_output=f"gave up after {sub.attempts} attempts")
            s.commit()
            r.xack(jobs.STREAM, jobs.GROUP, msg_id)
            publish_final(r, sub)
            log.error("submission %s: too many attempts, marked IE", sub.id)
            return

        problem = sub.problem
        sub.status = RUNNING
        sub.attempts += 1
        sub.testset_hash = problem.testset_hash
        s.commit()
        events.publish(r, sub.user_id, {"type": "submission.update", "id": sub.id,
                                        "status": RUNNING, "test": None})
        log.info("submission %s: judging %s/%s (attempt %s)",
                 sub.id, problem.slug, sub.language, sub.attempts)

        def on_test_done(t) -> None:
            # Re-claiming our own message resets its idle timer, so other
            # workers don't think we died during a long run of tests.
            r.xclaim(jobs.STREAM, jobs.GROUP, consumer, 0, [msg_id], justid=True)
            events.publish(r, sub.user_id, {"type": "submission.update", "id": sub.id,
                                            "status": RUNNING, "test": t.index,
                                            "test_verdict": t.verdict})

        try:
            if not problem.testset_hash or not tests_dir(problem.testset_hash).is_dir():
                raise FileNotFoundError(f"tests for '{problem.slug}' are missing on this machine")
            res = judge(
                source=sub.source.encode(),
                lang=LANGUAGES[sub.language],
                tests_dir=tests_dir(problem.testset_hash),
                time_limit_s=problem.time_limit_ms / 1000,
                memory_limit_kb=problem.memory_limit_mb * 1024,
                sandbox_factory=factory,
                checker=problem.checker,
                on_progress=on_test_done,
            )
        except FileNotFoundError as e:
            finish(sub, "IE", compile_output=str(e))
        except Exception:
            # Sandbox or system failure: put it back and let it be retried
            # (by reclaim(), after RECLAIM_IDLE_MS). Don't ACK.
            log.exception("submission %s: internal error, will retry", sub.id)
            sub.status = QUEUED
            s.commit()
            return
        else:
            finish(
                sub, res.verdict,
                compile_output=res.compile_output,
                tests=[{"index": t.index, "verdict": t.verdict,
                        "time_ms": round(t.time_s * 1000), "memory_kb": t.memory_kb,
                        "message": t.message} for t in res.tests],
                time_ms=round(res.time_s * 1000),
                memory_kb=res.memory_kb,
            )
        s.commit()
        r.xack(jobs.STREAM, jobs.GROUP, msg_id)
        publish_final(r, sub)
        log.info("submission %s: %s (%s ms, %s KB)", sub.id, sub.verdict, sub.time_ms, sub.memory_kb)


def publish_final(r: redis.Redis, sub: Submission) -> None:
    events.publish(r, sub.user_id, {"type": "submission.final", "id": sub.id, "status": DONE,
                                    "verdict": sub.verdict, "time_ms": sub.time_ms,
                                    "memory_kb": sub.memory_kb})


def reclaim(r: redis.Redis, consumer: str, factory, min_idle_ms: int = config.RECLAIM_IDLE_MS) -> int:
    """Take over jobs that another worker started but never finished."""
    _next, messages, _deleted = r.xautoclaim(
        jobs.STREAM, jobs.GROUP, consumer, min_idle_time=min_idle_ms, start_id="0-0", count=10)
    for msg_id, fields in messages:
        log.warning("reclaimed stalled job %s (submission %s)", msg_id, fields.get("id"))
        handle(r, msg_id, int(fields["id"]), consumer, factory)
    return len(messages)


def run_once(r: redis.Redis, consumer: str, factory, block_ms: int = 5000) -> int:
    """Read and judge up to one new job. Returns how many were handled."""
    resp = r.xreadgroup(jobs.GROUP, consumer, {jobs.STREAM: ">"}, count=1, block=block_ms)
    handled = 0
    for _stream, messages in resp or []:
        for msg_id, fields in messages:
            handle(r, msg_id, int(fields["id"]), consumer, factory)
            handled += 1
    return handled


def main() -> None:
    ap = argparse.ArgumentParser(prog="judge.worker")
    ap.add_argument("--box-id", type=int, default=0, help="isolate box for this worker (unique per worker)")
    ap.add_argument("--sandbox", default=config.SANDBOX, choices=["isolate", "isolate-nocg", "local"])
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    consumer = f"worker-{args.box_id}"
    factory = sandbox_factory(args.box_id, args.sandbox)
    r = jobs.connect()
    jobs.ensure_group(r)

    stopping = False

    def stop(signum, _frame):
        nonlocal stopping
        stopping = True
        log.info("stopping after the current job (signal %s)", signum)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    log.info("%s ready (sandbox=%s), waiting for jobs on %s", consumer, args.sandbox, jobs.STREAM)
    last_reclaim = 0.0
    while not stopping:
        try:
            jobs.heartbeat(r, consumer)        # shows up in /health while running
            if time.monotonic() - last_reclaim > 30:
                reclaim(r, consumer, factory)
                last_reclaim = time.monotonic()
            run_once(r, consumer, factory, block_ms=2000)
        except redis.ConnectionError:
            log.error("lost connection to Redis, retrying in 3 s")
            time.sleep(3)
    try:
        r.delete(f"{jobs.HEARTBEAT}:{consumer}")
    except redis.RedisError:
        pass
    log.info("%s stopped", consumer)


if __name__ == "__main__":
    main()
