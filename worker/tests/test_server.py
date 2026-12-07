"""End-to-end: API -> Postgres + Redis -> worker -> verdict.

Needs PostgreSQL (database oj_test) and Redis running; skipped otherwise.
Uses the local sandbox, so it needs g++ but not isolate.
"""
from pathlib import Path

import pytest

from judge import jobs
from judge.db import Base, Session, Submission, engine
from judge.sandbox import LocalSandbox
from judge.worker import reclaim, run_once

try:
    r = jobs.connect()
    r.ping()
    with engine.connect():
        pass
except Exception as e:  # pragma: no cover
    pytest.skip(f"needs PostgreSQL + Redis: {e}", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402

from judge.server import app  # noqa: E402

client = TestClient(app)
SOL = Path(__file__).resolve().parents[2] / "problems" / "aplusb" / "solutions"


@pytest.fixture(autouse=True)
def clean_state():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    r.delete(jobs.STREAM)
    jobs.ensure_group(r)
    yield


def submit(name: str, problem: str = "aplusb"):
    lang = "py" if name.endswith(".py") else "cpp"
    return client.post("/submissions", json={"problem": problem, "language": lang,
                                             "source": (SOL / name).read_text()})


def work_all():
    while run_once(r, "worker-test", LocalSandbox, block_ms=100):
        pass


def test_submit_is_queued_then_judged():
    resp = submit("ac.cpp")
    assert resp.status_code == 202
    sid = resp.json()["id"]
    assert resp.json()["status"] == "QUEUED" and resp.json()["verdict"] is None

    work_all()
    body = client.get(f"/submissions/{sid}").json()
    assert body["status"] == "DONE" and body["verdict"] == "AC"
    assert len(body["tests"]) == 4 and "long long" in body["source"]


def test_several_verdicts_in_queue_order():
    ids = {name: submit(name).json()["id"] for name in ["wa.cpp", "ce.cpp", "re.py", "ac.py"]}
    work_all()
    got = {name: client.get(f"/submissions/{i}").json()["verdict"] for name, i in ids.items()}
    assert got == {"wa.cpp": "WA", "ce.cpp": "CE", "re.py": "RE", "ac.py": "AC"}
    listing = client.get("/submissions").json()
    assert [s["id"] for s in listing] == sorted(ids.values(), reverse=True)
    assert "source" not in listing[0]


def test_crashed_worker_job_is_reclaimed():
    sid = submit("ac.cpp").json()["id"]
    # A worker reads the job, then "dies" without judging or acking it.
    r.xreadgroup(jobs.GROUP, "worker-dead", {jobs.STREAM: ">"}, count=1)
    assert run_once(r, "worker-alive", LocalSandbox, block_ms=100) == 0  # nothing new
    assert reclaim(r, "worker-alive", LocalSandbox, min_idle_ms=0) == 1
    assert client.get(f"/submissions/{sid}").json()["verdict"] == "AC"
    assert r.xpending(jobs.STREAM, jobs.GROUP)["pending"] == 0


def test_duplicate_message_is_not_judged_twice():
    sid = submit("ac.cpp").json()["id"]
    work_all()
    jobs.enqueue(r, sid)        # same id queued again
    work_all()
    with Session() as s:
        assert s.get(Submission, sid).attempts == 1


def test_gives_up_after_max_attempts():
    sid = submit("ac.cpp").json()["id"]
    with Session() as s:
        s.get(Submission, sid).attempts = 3
        s.commit()
    work_all()
    assert client.get(f"/submissions/{sid}").json()["verdict"] == "IE"


def test_validation():
    assert submit("ac.cpp", problem="nope").status_code == 404
    assert submit("ac.cpp", problem="../problems").status_code == 404
    assert client.post("/submissions", json={"problem": "aplusb", "language": "rust",
                                             "source": "x"}).status_code == 422
    assert client.post("/submissions", json={"problem": "aplusb", "language": "cpp",
                                             "source": "x" * 70000}).status_code == 413
    assert client.get("/submissions/999999").status_code == 404
    assert r.xlen(jobs.STREAM) == 0   # nothing invalid reached the queue
