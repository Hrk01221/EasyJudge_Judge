"""HTTP judge service: POST code, get a verdict back.

    uvicorn judge.server:app --port 8000

Config (environment variables):
    OJ_SANDBOX       isolate | isolate-nocg | local     (default isolate-nocg)
    OJ_PROBLEMS_DIR  folder with one sub-folder per problem (default ../problems)
    OJ_MAX_PARALLEL  submissions judged at once          (default CPU count - 1)

Judging is synchronous for now: the request waits until all tests finish.
Milestone 1 replaces this with a queue + worker, reusing the same judge().
"""
from __future__ import annotations

import json
import os
import queue
import re
from contextlib import contextmanager
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from .languages import LANGUAGES
from .runner import judge
from .sandbox import IsolateSandbox, LocalSandbox

SANDBOX = os.environ.get("OJ_SANDBOX", "isolate-nocg")
PROBLEMS_DIR = Path(os.environ.get("OJ_PROBLEMS_DIR",
                                   Path(__file__).resolve().parents[2] / "problems"))
MAX_PARALLEL = int(os.environ.get("OJ_MAX_PARALLEL", max(1, (os.cpu_count() or 2) - 1)))
MAX_SOURCE_BYTES = 64 * 1024
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

if SANDBOX not in ("isolate", "isolate-nocg", "local"):
    raise RuntimeError(f"OJ_SANDBOX must be isolate, isolate-nocg or local, not {SANDBOX!r}")


class BoxPool:
    """Hands out isolate box IDs so parallel submissions never share a box.

    A submission holds one ID for its whole run (compile + every test).
    When all IDs are taken, the next submission waits for one to free up.
    """

    def __init__(self, size: int):
        self._free: queue.Queue[int] = queue.Queue()
        for i in range(size):
            self._free.put(i)

    @contextmanager
    def acquire(self):
        box_id = self._free.get()
        try:
            yield box_id
        finally:
            self._free.put(box_id)


pool = BoxPool(MAX_PARALLEL)
app = FastAPI(title="Easy Judge", version="0.1")


class SubmitRequest(BaseModel):
    problem: str = Field(examples=["aplusb"])
    language: Literal["cpp", "py"] = Field(examples=["cpp"])
    source: str = Field(examples=["#include <bits/stdc++.h>\nint main(){long long a,b;std::cin>>a>>b;std::cout<<a+b;}"])
    run_all_tests: bool = False


class TestOut(BaseModel):
    index: int
    verdict: str
    time_ms: int
    memory_kb: int
    message: str


class VerdictOut(BaseModel):
    verdict: str
    time_ms: int
    memory_kb: int
    tests: list[TestOut]
    compile_output: str


def load_problem(slug: str) -> dict:
    if not SLUG_RE.match(slug):          # also blocks path tricks like ../../etc
        raise HTTPException(404, f"unknown problem '{slug}'")
    cfg_path = PROBLEMS_DIR / slug / "problem.json"
    if not cfg_path.is_file():
        raise HTTPException(404, f"unknown problem '{slug}'")
    cfg = json.loads(cfg_path.read_text())
    cfg["slug"] = slug
    return cfg


def make_factory(box_id: int):
    if SANDBOX == "local":
        return LocalSandbox
    return partial(IsolateSandbox, box_id=box_id, cgroups=SANDBOX == "isolate")


def run_judge(req: SubmitRequest, cfg: dict):
    with pool.acquire() as box_id:
        return judge(
            source=req.source.encode(),
            lang=LANGUAGES[req.language],
            tests_dir=PROBLEMS_DIR / cfg["slug"] / "tests",
            time_limit_s=cfg["time_limit_ms"] / 1000,
            memory_limit_kb=cfg["memory_limit_mb"] * 1024,
            sandbox_factory=make_factory(box_id),
            checker=cfg.get("checker", "token"),
            stop_on_first_fail=not req.run_all_tests,
        )


@app.get("/health")
def health():
    return {"status": "ok", "sandbox": SANDBOX, "max_parallel": MAX_PARALLEL}


@app.get("/problems")
def list_problems():
    out = []
    for d in sorted(p for p in PROBLEMS_DIR.iterdir() if (p / "problem.json").is_file()):
        cfg = load_problem(d.name)
        out.append({"slug": d.name, "title": cfg.get("title", d.name),
                    "time_limit_ms": cfg["time_limit_ms"],
                    "memory_limit_mb": cfg["memory_limit_mb"]})
    return out


@app.post("/judge", response_model=VerdictOut)
async def submit(req: SubmitRequest):
    if len(req.source.encode()) > MAX_SOURCE_BYTES:
        raise HTTPException(413, f"source is larger than {MAX_SOURCE_BYTES // 1024} KB")
    cfg = load_problem(req.problem)
    try:
        # judge() blocks (compiles, runs tests), so keep it off the event loop.
        res = await run_in_threadpool(run_judge, req, cfg)
    except Exception as e:  # sandbox broken, isolate missing, ...
        return VerdictOut(verdict="IE", time_ms=0, memory_kb=0, tests=[],
                          compile_output=f"internal error: {e}")
    return VerdictOut(
        verdict=res.verdict,
        time_ms=round(res.time_s * 1000),
        memory_kb=res.memory_kb,
        tests=[TestOut(index=t.index, verdict=t.verdict, time_ms=round(t.time_s * 1000),
                       memory_kb=t.memory_kb, message=t.message) for t in res.tests],
        compile_output=res.compile_output,
    )
