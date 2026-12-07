"""HTTP API: accepts submissions, queues them, reports verdicts.

    uvicorn judge.server:app --port 8000

The API never runs user code. POST /submissions saves the code, puts its
id on the Redis queue and returns immediately; a separate worker process
(python3 -m judge.worker) judges it. Poll GET /submissions/{id} for the result.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from . import config, jobs
from .db import DONE, Session, Submission
from .problems import ProblemNotFound, list_problems, load_problem

redis_client = jobs.connect()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    jobs.ensure_group(redis_client)    # create the queue on first start
    yield


app = FastAPI(title="Easy Judge", version="0.2", lifespan=lifespan)


class SubmitRequest(BaseModel):
    problem: str = Field(examples=["aplusb"])
    language: Literal["cpp", "py"] = Field(examples=["cpp"])
    source: str = Field(examples=["#include <bits/stdc++.h>\nint main(){long long a,b;std::cin>>a>>b;std::cout<<a+b;}"])


class SubmissionOut(BaseModel):
    id: int
    problem: str
    language: str
    status: str                   # QUEUED, RUNNING, DONE
    verdict: str | None           # AC WA TLE MLE RE OLE CE IE, once DONE
    time_ms: int | None
    memory_kb: int | None
    tests: list[dict] | None
    compile_output: str | None
    created_at: datetime
    judged_at: datetime | None

    model_config = {"from_attributes": True}


class SubmissionDetail(SubmissionOut):
    source: str


@app.get("/health")
def health():
    group = next(g for g in redis_client.xinfo_groups(jobs.STREAM) if g["name"] == jobs.GROUP)
    return {"status": "ok",
            "waiting": group.get("lag"),        # queued, not yet picked up (Redis 7+)
            "in_progress": group["pending"],    # picked up by a worker, not finished
            "workers": group["consumers"]}


@app.get("/problems")
def problems():
    return list_problems()


@app.post("/submissions", status_code=202, response_model=SubmissionOut)
def create_submission(req: SubmitRequest):
    if len(req.source.encode()) > config.MAX_SOURCE_BYTES:
        raise HTTPException(413, f"source is larger than {config.MAX_SOURCE_BYTES // 1024} KB")
    try:
        load_problem(req.problem)
    except ProblemNotFound:
        raise HTTPException(404, f"unknown problem '{req.problem}'")

    with Session() as s:
        sub = Submission(problem=req.problem, language=req.language, source=req.source)
        s.add(sub)
        s.commit()                      # row exists before the job does
        try:
            jobs.enqueue(redis_client, sub.id)
        except Exception:
            sub.status, sub.verdict = DONE, "IE"
            sub.compile_output = "judge queue unavailable, please resubmit"
            s.commit()
            raise HTTPException(503, "judge queue unavailable")
        return sub


@app.get("/submissions/{submission_id}", response_model=SubmissionDetail)
def get_submission(submission_id: int):
    with Session() as s:
        sub = s.get(Submission, submission_id)
        if sub is None:
            raise HTTPException(404, "submission not found")
        return sub


@app.get("/submissions", response_model=list[SubmissionOut])
def list_submissions(problem: str | None = None, limit: int = 20):
    limit = max(1, min(limit, 100))
    q = select(Submission).order_by(Submission.id.desc()).limit(limit)
    if problem:
        q = q.where(Submission.problem == problem)
    with Session() as s:
        return s.scalars(q).all()
