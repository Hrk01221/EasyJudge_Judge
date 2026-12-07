"""Submit code, read verdicts."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from .. import config, jobs
from ..db import DONE, Problem, Submission, User
from .deps import current_user, get_db, optional_user, redis_client
from .problems import visible_problem

router = APIRouter(prefix="/submissions", tags=["submissions"])


class SubmitIn(BaseModel):
    problem: str = Field(examples=["aplusb"])
    language: Literal["cpp", "py"] = Field(examples=["cpp"])
    source: str = Field(examples=["#include <bits/stdc++.h>\nint main(){long long a,b;std::cin>>a>>b;std::cout<<a+b;}"])


class TestResultOut(BaseModel):
    index: int
    verdict: str
    time_ms: int
    memory_kb: int
    message: str


class SubmissionOut(BaseModel):
    id: int
    problem: str                  # slug
    user: str                     # handle
    language: str
    status: str                   # QUEUED, RUNNING, DONE
    verdict: str | None           # AC WA TLE MLE RE OLE CE IE, once DONE
    time_ms: int | None
    memory_kb: int | None
    created_at: datetime
    judged_at: datetime | None


class SubmissionDetail(SubmissionOut):
    tests: list[TestResultOut]
    compile_output: str | None
    source: str | None            # only for the author and admins


def summary(s: Submission) -> dict:
    return dict(id=s.id, problem=s.problem.slug, user=s.user.handle, language=s.language,
                status=s.status, verdict=s.verdict, time_ms=s.time_ms, memory_kb=s.memory_kb,
                created_at=s.created_at, judged_at=s.judged_at)


def to_detail(s: Submission, viewer: User | None) -> SubmissionDetail:
    is_owner = viewer is not None and (viewer.id == s.user_id or viewer.is_admin)
    tests = []
    for t in s.tests or []:
        t = dict(t)
        # Checker messages quote the expected answer ("expected '42', found
        # '41'"), so for hidden tests only admins may see them.
        if not (viewer and viewer.is_admin) and t["index"] > s.problem.sample_count:
            t["message"] = ""
        tests.append(t)
    return SubmissionDetail(**summary(s), tests=tests,
                            compile_output=s.compile_output if is_owner else None,
                            source=s.source if is_owner else None)


@router.post("", status_code=202, response_model=SubmissionDetail)
def create_submission(body: SubmitIn, db: OrmSession = Depends(get_db),
                      user: User = Depends(current_user)):
    if len(body.source.encode()) > config.MAX_SOURCE_BYTES:
        raise HTTPException(413, f"source is larger than {config.MAX_SOURCE_BYTES // 1024} KB")
    problem = visible_problem(db, body.problem, user)
    if not problem.testset_hash:
        raise HTTPException(status.HTTP_409_CONFLICT, "this problem has no tests yet")

    # One submission per user every SUBMIT_COOLDOWN_S seconds (admins exempt).
    if not user.is_admin and config.SUBMIT_COOLDOWN_S > 0:
        key = f"cooldown:submit:{user.id}"
        if not redis_client.set(key, 1, nx=True, ex=config.SUBMIT_COOLDOWN_S):
            wait = max(1, redis_client.ttl(key))
            raise HTTPException(429, f"wait {wait} s before submitting again",
                                headers={"Retry-After": str(wait)})

    sub = Submission(user=user, problem=problem, language=body.language, source=body.source)
    db.add(sub)
    db.commit()                         # row exists before the job does
    try:
        jobs.enqueue(redis_client, sub.id)
    except Exception:
        sub.status, sub.verdict = DONE, "IE"
        sub.compile_output = "judge queue unavailable, please resubmit"
        db.commit()
        raise HTTPException(503, "judge queue unavailable")
    return to_detail(sub, user)


@router.get("/{submission_id}", response_model=SubmissionDetail)
def get_submission(submission_id: int, db: OrmSession = Depends(get_db),
                   viewer: User | None = Depends(optional_user)):
    sub = db.get(Submission, submission_id)
    if sub is None or not (sub.problem.is_public or (viewer and viewer.is_admin)):
        raise HTTPException(404, "submission not found")
    return to_detail(sub, viewer)


@router.get("", response_model=list[SubmissionOut])
def list_submissions(problem: str | None = None, user: str | None = None,
                     before: int | None = None, limit: int = 20,
                     db: OrmSession = Depends(get_db),
                     viewer: User | None = Depends(optional_user)):
    """Newest first. Page with `before=<smallest id you have>`."""
    limit = max(1, min(limit, 100))
    q = select(Submission).join(Submission.problem).join(Submission.user) \
        .order_by(Submission.id.desc()).limit(limit)
    if not (viewer and viewer.is_admin):
        q = q.where(Problem.is_public)
    if problem:
        q = q.where(Problem.slug == problem)
    if user:
        q = q.where(User.handle == user)
    if before:
        q = q.where(Submission.id < before)
    return [summary(s) for s in db.scalars(q).unique()]
