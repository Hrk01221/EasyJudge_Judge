"""Command line: judge one source file against a problem folder.

    python -m judge.cli run SOLUTION PROBLEM_DIR [--sandbox local|isolate|isolate-nocg]

PROBLEM_DIR contains problem.json and tests/N.in, tests/N.ans.
"""
from __future__ import annotations

import argparse
import json
import sys
from functools import partial
from pathlib import Path

from .languages import EXT_TO_LANG, LANGUAGES
from .runner import TestResult, judge
from .sandbox import IsolateSandbox, LocalSandbox

COLORS = {"AC": "\033[32m", "WA": "\033[31m", "TLE": "\033[33m", "MLE": "\033[33m",
          "RE": "\033[35m", "OLE": "\033[33m", "CE": "\033[36m", "IE": "\033[41m"}
RESET = "\033[0m"


def color(v: str) -> str:
    return f"{COLORS.get(v, '')}{v}{RESET}" if sys.stdout.isatty() else v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="judge")
    sub = ap.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="judge a solution")
    run.add_argument("solution", type=Path)
    run.add_argument("problem", type=Path)
    run.add_argument("--lang", choices=sorted(LANGUAGES))
    run.add_argument("--sandbox", choices=["local", "isolate", "isolate-nocg"], default="isolate")
    run.add_argument("--box-id", type=int, default=0)
    run.add_argument("--all", action="store_true", help="run every test, don't stop at first failure")
    args = ap.parse_args(argv)

    cfg = json.loads((args.problem / "problem.json").read_text())
    lang_key = args.lang or EXT_TO_LANG.get(args.solution.suffix)
    if lang_key not in LANGUAGES:
        ap.error(f"unknown language for {args.solution}; pass --lang")
    lang = LANGUAGES[lang_key]

    if args.sandbox == "local":
        print("warning: local sandbox has NO isolation, run only trusted code", file=sys.stderr)
        factory = LocalSandbox
    else:
        factory = partial(IsolateSandbox, box_id=args.box_id, cgroups=args.sandbox == "isolate")

    def progress(t: TestResult) -> None:
        print(f"  test {t.index:>3}  {color(t.verdict):<14} {t.time_s * 1000:7.0f} ms "
              f"{t.memory_kb / 1024:8.1f} MB  {t.message}")

    print(f"{args.solution.name} [{lang.key}] on {args.problem.name}  "
          f"(TL {cfg['time_limit_ms']} ms, ML {cfg['memory_limit_mb']} MB)")
    res = judge(
        source=args.solution.read_bytes(),
        lang=lang,
        tests_dir=args.problem / "tests",
        time_limit_s=cfg["time_limit_ms"] / 1000,
        memory_limit_kb=cfg["memory_limit_mb"] * 1024,
        sandbox_factory=factory,
        checker=cfg.get("checker", "token"),
        stop_on_first_fail=not args.all,
        on_progress=progress,
    )
    if res.verdict == "CE":
        print(res.compile_output.rstrip())
    print(f"verdict: {color(res.verdict)}  time {res.time_s * 1000:.0f} ms  "
          f"memory {res.memory_kb / 1024:.1f} MB")
    return 0 if res.verdict == "AC" else 1


if __name__ == "__main__":
    sys.exit(main())
