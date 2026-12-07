"""End-to-end tests of the HTTP service with the local sandbox (needs g++)."""
import os
from pathlib import Path

os.environ.setdefault("OJ_SANDBOX", "local")

from fastapi.testclient import TestClient  # noqa: E402

from judge.server import app  # noqa: E402

client = TestClient(app)
SOL = Path(__file__).resolve().parents[2] / "problems" / "aplusb" / "solutions"


def post(name: str, problem: str = "aplusb", **extra):
    lang = "py" if name.endswith(".py") else "cpp"
    return client.post("/judge", json={"problem": problem, "language": lang,
                                       "source": (SOL / name).read_text(), **extra})


def test_problem_list():
    slugs = [p["slug"] for p in client.get("/problems").json()]
    assert "aplusb" in slugs


def test_accepted_and_wrong():
    r = post("ac.cpp")
    assert r.status_code == 200 and r.json()["verdict"] == "AC"
    assert len(r.json()["tests"]) == 4
    assert post("wa.cpp").json()["verdict"] == "WA"


def test_compile_error_returns_compiler_output():
    body = post("ce.cpp").json()
    assert body["verdict"] == "CE" and "undefined_variable" in body["compile_output"]


def test_run_all_tests_keeps_going_after_failure():
    body = post("wa.cpp", run_all_tests=True).json()
    assert body["verdict"] == "WA" and len(body["tests"]) == 4


def test_rejects_unknown_problem_and_path_tricks():
    assert post("ac.cpp", problem="nope").status_code == 404
    assert post("ac.cpp", problem="../problems").status_code == 404


def test_rejects_unknown_language_and_huge_source():
    r = client.post("/judge", json={"problem": "aplusb", "language": "rust", "source": "x"})
    assert r.status_code == 422
    r = client.post("/judge", json={"problem": "aplusb", "language": "cpp", "source": "x" * 70000})
    assert r.status_code == 413
