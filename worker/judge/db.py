"""Database models. Create the tables with:  python3 -m judge.db

Milestone 2 moves schema changes to Alembic migrations; until then
create_all() is enough (it only creates tables that don't exist yet).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, create_engine, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from . import config

engine = create_engine(config.DATABASE_URL, pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)

# Submission.status
QUEUED, RUNNING, DONE = "QUEUED", "RUNNING", "DONE"


class Base(DeclarativeBase):
    pass


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    problem: Mapped[str] = mapped_column(String(64), index=True)
    language: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(Text)

    status: Mapped[str] = mapped_column(String(16), default=QUEUED, index=True)
    verdict: Mapped[str | None] = mapped_column(String(8))      # set when DONE
    time_ms: Mapped[int | None] = mapped_column(Integer)
    memory_kb: Mapped[int | None] = mapped_column(Integer)
    compile_output: Mapped[str | None] = mapped_column(Text)
    # Per-test results as a JSON list. Milestone 2 can move this to its own
    # submission_results table once we need to query individual tests.
    tests: Mapped[list | None] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    judged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def init_db() -> None:
    Base.metadata.create_all(engine)


if __name__ == "__main__":
    init_db()
    print(f"tables ready in {engine.url.render_as_string(hide_password=True)}")
