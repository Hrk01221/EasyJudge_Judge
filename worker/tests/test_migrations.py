"""The Alembic migrations must build exactly the schema the models describe."""
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from judge.db import Base, engine

try:
    with engine.connect():
        pass
except Exception as e:  # pragma: no cover
    pytest.skip(f"needs PostgreSQL: {e}", allow_module_level=True)

INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def test_upgrade_matches_models_and_downgrade_works():
    Base.metadata.drop_all(engine)
    with engine.begin() as c:
        c.execute(text("DROP TABLE IF EXISTS alembic_version"))
    cfg = Config(str(INI))

    command.upgrade(cfg, "head")
    assert {"users", "problems", "submissions"} <= set(inspect(engine).get_table_names())
    command.check(cfg)              # raises if models and migrations disagree

    command.downgrade(cfg, "base")
    assert not {"users", "problems", "submissions"} & set(inspect(engine).get_table_names())
    Base.metadata.create_all(engine)    # leave a usable schema for other tests
