"""Problems: public list/detail, admin create/update and test upload."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from .. import config
from ..db import Problem, User
from ..problems import SLUG_RE
from ..testsets import TestsetError, read_samples, store_zip
from .deps import admin_user, get_db, optional_user

router = APIRouter(prefix="/problems", tags=["problems"])


class ProblemIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    statement_md: str = Field(default="", max_length=64 * 1024,
                              description="Markdown; use $...$ for math")
    time_limit_ms: int = Field(default=1000, ge=100, le=15000)
    memory_limit_mb: int = Field(default=256, ge=16, le=1024)
    checker: Literal["token", "float"] = "token"
    sample_count: int = Field(default=1, ge=0, le=10)
    is_public: bool = False


class ProblemSummary(BaseModel):
    slug: str
    title: str
    time_limit_ms: int
    memory_limit_mb: int
    is_public: bool
    test_count: int
    model_config = {"from_attributes": True}


class Sample(BaseModel):
    input: str
    output: str


class ProblemDetail(ProblemSummary):
    statement_md: str
    checker: str
    sample_count: int
    samples: list[Sample]


def visible_problem(db: OrmSession, slug: str, user: User | None) -> Problem:
    """The problem, if this user may see it; 404 otherwise (hidden ones don't leak)."""
    problem = db.scalar(select(Problem).where(Problem.slug == slug))
    if problem is None or not (problem.is_public or (user and user.is_admin)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown problem '{slug}'")
    return problem


def detail(p: Problem) -> ProblemDetail:
    return ProblemDetail(
        **ProblemSummary.model_validate(p).model_dump(),
        statement_md=p.statement_md, checker=p.checker, sample_count=p.sample_count,
        samples=read_samples(p.testset_hash, min(p.sample_count, p.test_count)))


@router.get("", response_model=list[ProblemSummary])
def list_problems(db: OrmSession = Depends(get_db), user: User | None = Depends(optional_user)):
    q = select(Problem).order_by(Problem.id)
    if not (user and user.is_admin):
        q = q.where(Problem.is_public)
    return db.scalars(q).all()


@router.get("/{slug}", response_model=ProblemDetail)
def get_problem(slug: str, db: OrmSession = Depends(get_db),
                user: User | None = Depends(optional_user)):
    return detail(visible_problem(db, slug, user))


@router.put("/{slug}", response_model=ProblemDetail)
def put_problem(slug: str, body: ProblemIn, response: Response,
                db: OrmSession = Depends(get_db), _admin: User = Depends(admin_user)):
    """Create the problem, or update it if the slug exists (admin)."""
    if not SLUG_RE.match(slug):
        raise HTTPException(422, "slug: lowercase letters, digits, '-' and '_' (max 64)")
    problem = db.scalar(select(Problem).where(Problem.slug == slug))
    if problem is None:
        problem = Problem(slug=slug)
        db.add(problem)
        response.status_code = status.HTTP_201_CREATED
    for field, value in body.model_dump().items():
        setattr(problem, field, value)
    db.commit()
    return detail(problem)


@router.post("/{slug}/tests", response_model=ProblemDetail)
def upload_tests(slug: str, file: UploadFile = File(description="zip of 1.in, 1.ans, 2.in, ..."),
                 db: OrmSession = Depends(get_db), admin: User = Depends(admin_user)):
    """Replace the problem's tests with a zip (admin)."""
    problem = visible_problem(db, slug, admin)
    # A plain `def` endpoint runs in a worker thread, so reading and unzipping
    # here doesn't block other requests.
    data = file.file.read(config.MAX_TESTS_ZIP_BYTES + 1)
    try:
        problem.testset_hash, problem.test_count = store_zip(data)
    except TestsetError as e:
        raise HTTPException(422, str(e))
    db.commit()
    return detail(problem)
