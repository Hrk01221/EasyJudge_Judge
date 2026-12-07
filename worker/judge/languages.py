"""Language definitions: how to compile and run a submission inside the box.

Paths are resolved on the host once. isolate mounts /usr, /bin and /lib into
the box by default, so the same absolute paths work inside it.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass


def _which(name: str, fallback: str) -> str:
    return shutil.which(name) or fallback


@dataclass(frozen=True)
class Language:
    key: str
    source_name: str
    compile_cmd: list[str] | None
    run_cmd: list[str]
    run_processes: int = 1       # max processes/threads while running tests
    compile_processes: int = 64  # g++ spawns cc1plus, as, ld


GXX = _which("g++", "/usr/bin/g++")
PY = _which("python3", "/usr/bin/python3")

LANGUAGES: dict[str, Language] = {
    "cpp": Language(
        key="cpp",
        source_name="main.cpp",
        compile_cmd=[GXX, "-O2", "-std=c++20", "-pipe", "-o", "main", "main.cpp"],
        run_cmd=["./main"],
    ),
    "py": Language(
        key="py",
        source_name="main.py",
        # Syntax check only, so a SyntaxError becomes CE instead of RE.
        compile_cmd=[PY, "-m", "py_compile", "main.py"],
        run_cmd=[PY, "main.py"],
    ),
}

EXT_TO_LANG = {".cpp": "cpp", ".cc": "cpp", ".py": "py"}
