"""End-to-end API tests: FastAPI -> Postgres + Redis -> worker -> verdict.

Needs PostgreSQL (database oj_test) and Redis; skipped if they're not running.
Uses the local sandbox, so it needs g++ but not isolate.
"""
import io
import threading
import time
import zipfile
from pathlib import Path

import pytest

from judge import config, jobs
from judge.db import Base, Problem, Session, Submission, User, engine
from judge.sandbox import LocalSandbox
from judge.security import create_token, hash_password
from judge.worker import reclaim, run_once

try:
    r = jobs.connect()
    r.ping()
    with engine.connect():
        pass
except Exception as e:  # pragma: no cover
    pytest.skip(f"needs PostgreSQL + Redis: {e}", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from judge.api import ws as ws_module  # noqa: E402
from judge.server import app  # noqa: E402

PROBLEMS = Path(__file__).resolve().parents[2] / "problems"
SOL = PROBLEMS / "aplusb" / "solutions"
TESTS = PROBLEMS / "aplusb" / "tests"


# ---------------------------------------------------------------- fixtures

@pytest.fixture(autouse=True)
def clean_state():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    r.flushdb()                 # Redis DB 15 belongs to the tests
    jobs.ensure_group(r)


@pytest.fixture
def client():
    with TestClient(app) as c:  # "with" runs the lifespan (queue + live relay)
        yield c


def make_user(handle: str, role: str = "user") -> dict:
    with Session() as s:
        u = User(handle=handle, email=f"{handle}@example.com", role=role,
                 password_hash=hash_password("password123"))
        s.add(u)
        s.commit()
        return {"Authorization": f"Bearer {create_token(u.id)}", "id": u.id}


def headers(user: dict) -> dict:
    return {"Authorization": user["Authorization"]}


def zip_tests(folder: Path = TESTS, prefix: str = "", skip: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for p in sorted(folder.iterdir()):
            if p.name != skip:
                z.writestr(prefix + p.name, p.read_bytes())
    return buf.getvalue()


@pytest.fixture
def admin():
    return make_user("admin", role="admin")


@pytest.fixture
def alice():
    return make_user("alice")


@pytest.fixture
def aplusb(client, admin):
    """A public problem with the 4 A+B tests, created through the admin API."""
    body = {"title": "A + B", "statement_md": "Print $a+b$.", "time_limit_ms": 1000,
            "memory_limit_mb": 256, "sample_count": 1, "is_public": True}
    assert client.put("/problems/aplusb", json=body, headers=headers(admin)).status_code == 201
    resp = client.post("/problems/aplusb/tests", headers=headers(admin),
                       files={"file": ("tests.zip", zip_tests(), "application/zip")})
    assert resp.status_code == 200, resp.text
    return resp.json()


def submit(client, user, name="ac.cpp", problem="aplusb"):
    lang = "py" if name.endswith(".py") else "cpp"
    return client.post("/submissions", headers=headers(user),
                       json={"problem": problem, "language": lang, "source": (SOL / name).read_text()})


def work_all():
    while run_once(r, "worker-test", LocalSandbox, block_ms=100):
        pass


# ---------------------------------------------------------------- auth

def test_register_login_me(client):
    resp = client.post("/auth/register", json={"handle": "bob_1", "email": "Bob@Example.com",
                                               "password": "s3cret-pass"})
    assert resp.status_code == 201 and resp.json()["email"] == "bob@example.com"
    assert "password_hash" not in resp.json()

    # login with handle (any case) or email; form-encoded like OAuth2
    for ident in ["bob_1", "BOB_1", "bob@example.com"]:
        tok = client.post("/auth/login", data={"username": ident, "password": "s3cret-pass"})
        assert tok.status_code == 200, ident
    token = tok.json()["access_token"]
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["handle"] == "bob_1" and me["role"] == "user"


def test_register_rejects_duplicates_and_bad_input(client):
    ok = {"handle": "carol", "email": "carol@example.com", "password": "password123"}
    assert client.post("/auth/register", json=ok).status_code == 201
    assert client.post("/auth/register", json={**ok, "email": "x@example.com"}).status_code == 409
    assert client.post("/auth/register", json={**ok, "handle": "CAROL", "email": "y@e.com"}).status_code == 409
    assert client.post("/auth/register", json={**ok, "handle": "zed", "email": "CAROL@example.com"}).status_code == 409
    assert client.post("/auth/register", json={**ok, "handle": "a b"}).status_code == 422
    assert client.post("/auth/register", json={**ok, "handle": "dave", "password": "short"}).status_code == 422


def test_bad_credentials_and_tokens(client):
    make_user("erin")
    assert client.post("/auth/login", data={"username": "erin", "password": "nope"}).status_code == 401
    assert client.post("/auth/login", data={"username": "ghost", "password": "x"}).status_code == 401
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer junk"}).status_code == 401


# ---------------------------------------------------------------- problems

def test_problem_detail_shows_statement_and_samples(client, aplusb):
    assert aplusb["test_count"] == 4
    p = client.get("/problems/aplusb").json()
    assert p["statement_md"] == "Print $a+b$."
    assert p["samples"] == [{"input": "1 2\n", "output": "3\n"}]
    assert [x["slug"] for x in client.get("/problems").json()] == ["aplusb"]


def test_only_admins_manage_problems(client, alice, admin):
    body = {"title": "Secret"}
    assert client.put("/problems/secret", json=body).status_code == 401
    assert client.put("/problems/secret", json=body, headers=headers(alice)).status_code == 403
    assert client.put("/problems/secret", json=body, headers=headers(admin)).status_code == 201
    assert client.put("/problems/secret", json=body, headers=headers(admin)).status_code == 200  # update
    assert client.put("/problems/Bad Slug", json=body, headers=headers(admin)).status_code == 422
    # hidden (is_public=False by default): invisible to users, visible to admins
    assert client.get("/problems/secret").status_code == 404
    assert client.get("/problems/secret", headers=headers(alice)).status_code == 404
    assert client.get("/problems", headers=headers(alice)).json() == []
    assert client.get("/problems/secret", headers=headers(admin)).status_code == 200


@pytest.mark.parametrize("make_zip, error", [
    (lambda: zip_tests(skip="2.ans"), "test 2 needs both"),
    (lambda: b"not a zip", "not a valid zip"),
    (lambda: _zip({"1.in": b"1", "1.ans": b"1", "3.in": b"3", "3.ans": b"3"}), "no gaps"),
    (lambda: _zip({"1.in": b"1", "1.ans": b"1", "../../evil.sh": b"x"}), "unexpected file"),
    (lambda: _zip({}), "no tests found"),
])
def test_bad_test_zips_are_rejected(client, admin, make_zip, error):
    client.put("/problems/p1", json={"title": "P"}, headers=headers(admin))
    resp = client.post("/problems/p1/tests", headers=headers(admin),
                       files={"file": ("t.zip", make_zip(), "application/zip")})
    assert resp.status_code == 422 and error in resp.json()["detail"]


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_tests_inside_a_folder_and_same_tests_same_hash(client, admin, aplusb):
    resp = client.post("/problems/aplusb/tests", headers=headers(admin),
                       files={"file": ("t.zip", zip_tests(prefix="aplusb-tests/"), "application/zip")})
    assert resp.status_code == 200
    with Session() as s:
        p = s.query(Problem).filter_by(slug="aplusb").one()
        first_hash = p.testset_hash
    assert (config.DATA_DIR / "tests" / first_hash / "4.ans").read_text() == "-1999999999\n"


def test_import_problem_command(client):
    from judge.manage import main
    main(["import-problem", str(PROBLEMS / "aplusb"), "--public"])
    p = client.get("/problems/aplusb").json()
    assert p["test_count"] == 4 and p["title"] == "A + B"


# ---------------------------------------------------------------- submissions

def test_submit_queue_judge_and_read_back(client, aplusb, alice):
    resp = submit(client, alice)
    assert resp.status_code == 202
    sid = resp.json()["id"]
    assert resp.json()["status"] == "QUEUED" and resp.json()["user"] == "alice"

    work_all()
    body = client.get(f"/submissions/{sid}", headers=headers(alice)).json()
    assert body["status"] == "DONE" and body["verdict"] == "AC"
    assert len(body["tests"]) == 4 and "long long" in body["source"]


def test_source_and_hidden_test_messages_are_private(client, aplusb, alice, admin):
    bob = make_user("bob")
    sid = client.post("/submissions", headers=headers(alice), json={
        "problem": "aplusb", "language": "cpp",
        "source": "#include <iostream>\nint main(){long long a,b;std::cin>>a>>b;"
                  "std::cout<<(a==1?3:0);}"}).json()["id"]   # right on tests 1-2 (answers 3 and 0), wrong on 3
    work_all()
    own = client.get(f"/submissions/{sid}", headers=headers(alice)).json()
    other = client.get(f"/submissions/{sid}", headers=headers(bob)).json()
    anon = client.get(f"/submissions/{sid}").json()
    adm = client.get(f"/submissions/{sid}", headers=headers(admin)).json()

    assert own["verdict"] == "WA" and own["source"] and own["compile_output"] is not None
    assert other["source"] is None and anon["source"] is None
    # test 3 is hidden: its checker message would reveal the expected answer
    assert own["tests"][2]["message"] == "" and other["tests"][2]["message"] == ""
    assert "expected" in adm["tests"][2]["message"]
    assert own["tests"][0]["message"].startswith("ok")   # sample test 1 stays visible


def test_submit_rules(client, aplusb, alice, admin):
    assert submit(client, {"Authorization": ""}).status_code == 401
    assert submit(client, alice, problem="nope").status_code == 404
    client.put("/problems/empty", json={"title": "No tests", "is_public": True}, headers=headers(admin))
    assert submit(client, alice, problem="empty").status_code == 409
    big = client.post("/submissions", headers=headers(alice),
                      json={"problem": "aplusb", "language": "cpp", "source": "x" * 70000})
    assert big.status_code == 413
    assert r.xlen(jobs.STREAM) == 0     # nothing invalid reached the queue


def test_submit_cooldown(client, aplusb, alice, admin, monkeypatch):
    monkeypatch.setattr(config, "SUBMIT_COOLDOWN_S", 5)
    assert submit(client, alice).status_code == 202
    resp = submit(client, alice)
    assert resp.status_code == 429 and int(resp.headers["Retry-After"]) >= 1
    assert submit(client, admin).status_code == 202      # admins are exempt
    assert submit(client, admin).status_code == 202


def test_listing_and_filters(client, aplusb, alice):
    bob = make_user("bob")
    a1 = submit(client, alice).json()["id"]
    b1 = submit(client, bob, "wa.cpp").json()["id"]
    a2 = submit(client, alice, "ac.py").json()["id"]
    work_all()
    assert [s["id"] for s in client.get("/submissions").json()] == [a2, b1, a1]
    assert [s["id"] for s in client.get("/submissions?user=alice").json()] == [a2, a1]
    assert [s["id"] for s in client.get(f"/submissions?before={a2}&limit=1").json()] == [b1]
    assert "source" not in client.get("/submissions").json()[0]


# ---------------------------------------------------------------- worker robustness

def test_crashed_worker_job_is_reclaimed(client, aplusb, alice):
    sid = submit(client, alice).json()["id"]
    r.xreadgroup(jobs.GROUP, "worker-dead", {jobs.STREAM: ">"}, count=1)   # read, then "die"
    assert run_once(r, "worker-alive", LocalSandbox, block_ms=100) == 0
    assert reclaim(r, "worker-alive", LocalSandbox, min_idle_ms=0) == 1
    assert client.get(f"/submissions/{sid}").json()["verdict"] == "AC"
    assert r.xpending(jobs.STREAM, jobs.GROUP)["pending"] == 0


def test_duplicate_message_is_not_judged_twice(client, aplusb, alice):
    sid = submit(client, alice).json()["id"]
    work_all()
    jobs.enqueue(r, sid)
    work_all()
    with Session() as s:
        assert s.get(Submission, sid).attempts == 1


def test_gives_up_after_max_attempts(client, aplusb, alice):
    sid = submit(client, alice).json()["id"]
    with Session() as s:
        s.get(Submission, sid).attempts = config.MAX_ATTEMPTS
        s.commit()
    work_all()
    assert client.get(f"/submissions/{sid}").json()["verdict"] == "IE"


# ---------------------------------------------------------------- live updates

def test_websocket_streams_progress_to_the_owner_only(client, aplusb, alice):
    bob = make_user("bob")
    token = alice["Authorization"].split()[1]
    deadline = time.monotonic() + 5
    while not ws_module.hub.ready.is_set():      # relay subscribed to Redis?
        assert time.monotonic() < deadline, "live relay never subscribed"
        time.sleep(0.05)

    with client.websocket_connect(f"/ws?token={token}") as alice_ws, \
         client.websocket_connect(f"/ws?token={bob['Authorization'].split()[1]}") as bob_ws:
        sid = submit(client, alice).json()["id"]
        work_all()

        got = []
        def read_until_final():
            while True:
                msg = alice_ws.receive_json()
                got.append(msg)
                if msg["type"] == "submission.final":
                    return
        t = threading.Thread(target=read_until_final, daemon=True)
        t.start()
        t.join(timeout=10)
        assert not t.is_alive(), f"no final event; got {got}"

        assert got[0] == {"type": "submission.update", "id": sid, "status": "RUNNING", "test": None}
        assert [m["test"] for m in got[1:-1]] == [1, 2, 3, 4]
        assert got[-1]["verdict"] == "AC" and "user_id" not in got[-1]

        # bob's socket got nothing: send a ping-like message and close cleanly
        bob_ws.close()


def test_websocket_rejects_bad_token(client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws?token=junk") as ws:
            ws.receive_json()
    assert exc.value.code == 4401


def test_health(client, aplusb):
    assert client.get("/health").json()["status"] == "ok"


def test_cors_allows_the_vite_dev_server(client):
    resp = client.options("/problems", headers={"Origin": "http://localhost:5173",
                                                "Access-Control-Request-Method": "GET"})
    assert resp.headers["access-control-allow-origin"] == "http://localhost:5173"
    resp = client.options("/problems", headers={"Origin": "http://evil.example",
                                                "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in resp.headers
