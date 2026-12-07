"""Database models.

Schema changes go through Alembic (run from the worker/ folder):
    alembic revision --autogenerate -m "what changed"
    alembic upgrade head
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (Boolean, DateTime, ForeignKey, Integer, String, Text,
                        create_engine, func)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import (DeclarativeBase, Mapped, mapped_column, relationship,
                            sessionmaker)

from . import config

engine = create_engine(config.DATABASE_URL, pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)

# Submission.status
QUEUED, RUNNING, DONE = "QUEUED", "RUNNING", "DONE"


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    handle: Mapped[str] = mapped_column(String(24), unique=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="user")      # user | admin
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class Problem(Base):
    __tablename__ = "problems"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    statement_md: Mapped[str] = mapped_column(Text, default="")
    time_limit_ms: Mapped[int] = mapped_column(Integer, default=1000)
    memory_limit_mb: Mapped[int] = mapped_column(Integer, default=256)
    checker: Mapped[str] = mapped_column(String(16), default="token")  # token | float
    sample_count: Mapped[int] = mapped_column(Integer, default=1)      # first N tests shown
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)
    # Tests are stored content-addressed under DATA_DIR/tests/<testset_hash>/.
    # A new upload gets a new hash, so a running judge never sees half-replaced files.
    testset_hash: Mapped[str | None] = mapped_column(String(64))
    test_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    problem_id: Mapped[int] = mapped_column(ForeignKey("problems.id"), index=True)
    language: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(Text)

    status: Mapped[str] = mapped_column(String(16), default=QUEUED, index=True)
    verdict: Mapped[str | None] = mapped_column(String(8))      # set when DONE
    time_ms: Mapped[int | None] = mapped_column(Integer)
    memory_kb: Mapped[int | None] = mapped_column(Integer)
    compile_output: Mapped[str | None] = mapped_column(Text)
    tests: Mapped[list | None] = mapped_column(JSONB)           # per-test results
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    # The test set this submission was judged against (tests can be re-uploaded).
    testset_hash: Mapped[str | None] = mapped_column(String(64))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    judged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(lazy="joined")
    problem: Mapped[Problem] = relationship(lazy="joined")
