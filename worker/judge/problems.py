"""Problem folders on disk (problems/<slug>/), used by the CLI and for imports.

The running system reads problems from the database; a folder can be
imported with:  python3 -m judge.manage import-problem ../problems/aplusb
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def load_problem_folder(folder: Path) -> dict:
    """Read problem.json (+ optional statement.md) from a problem folder."""
    cfg = json.loads((folder / "problem.json").read_text())
    statement = folder / "statement.md"
    return {
        "slug": cfg.get("slug", folder.name),
        "title": cfg.get("title", folder.name),
        "statement_md": statement.read_text() if statement.exists() else cfg.get("statement_md", ""),
        "time_limit_ms": int(cfg["time_limit_ms"]),
        "memory_limit_mb": int(cfg["memory_limit_mb"]),
        "checker": cfg.get("checker", "token"),
        "sample_count": int(cfg.get("sample_count", 1)),
        "tests_dir": folder / "tests",
    }
