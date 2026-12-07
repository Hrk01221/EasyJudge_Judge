"""Problems live on disk for now: problems/<slug>/problem.json + tests/."""
from __future__ import annotations

import json
import re

from . import config

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class ProblemNotFound(Exception):
    pass


def load_problem(slug: str) -> dict:
    # The regex also blocks path tricks like "../../etc".
    if not SLUG_RE.match(slug):
        raise ProblemNotFound(slug)
    path = config.PROBLEMS_DIR / slug / "problem.json"
    if not path.is_file():
        raise ProblemNotFound(slug)
    cfg = json.loads(path.read_text())
    cfg["slug"] = slug
    cfg["tests_dir"] = config.PROBLEMS_DIR / slug / "tests"
    return cfg


def list_problems() -> list[dict]:
    out = []
    for d in sorted(config.PROBLEMS_DIR.iterdir()):
        if (d / "problem.json").is_file() and SLUG_RE.match(d.name):
            cfg = load_problem(d.name)
            out.append({"slug": d.name, "title": cfg.get("title", d.name),
                        "time_limit_ms": cfg["time_limit_ms"],
                        "memory_limit_mb": cfg["memory_limit_mb"]})
    return out
