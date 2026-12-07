"""The judging pipeline: compile once, then run every test in a fresh box."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import sandbox as sb
from .checkers import CHECKERS
from .languages import Language

COMPILE_LIMITS = sb.Limits(time_s=10, wall_s=20, memory_kb=512 * 1024, processes=64)
MAX_COMPILE_OUTPUT = 64 * 1024


@dataclass
class TestResult:
    index: int
    verdict: str
    time_s: float
    memory_kb: int
    message: str = ""


@dataclass
class JudgeResult:
    verdict: str                       # AC WA TLE MLE RE OLE CE IE
    time_s: float = 0.0                # max over tests
    memory_kb: int = 0                 # max over tests
    tests: list[TestResult] = field(default_factory=list)
    compile_output: str = ""


def discover_tests(tests_dir: Path) -> list[tuple[int, Path, Path]]:
    """Find N.in / N.ans pairs, sorted by N."""
    tests = []
    for inp in tests_dir.glob("*.in"):
        ans = inp.with_suffix(".ans")
        if inp.stem.isdigit() and ans.exists():
            tests.append((int(inp.stem), inp, ans))
    if not tests:
        raise FileNotFoundError(f"no N.in / N.ans pairs in {tests_dir}")
    return sorted(tests)


def classify(res: sb.RunResult, memory_limit_kb: int) -> str | None:
    """Verdict from the sandbox result alone; None means 'ask the checker'."""
    if res.status == sb.XX:
        return "IE"
    if res.status == sb.TO:
        return "TLE"
    if res.status == sb.OOM or res.memory_kb > memory_limit_kb:
        return "MLE"
    if res.status == sb.OLE:
        return "OLE"
    if res.status in (sb.SG, sb.RE):
        return "RE"
    return None


def judge(source: bytes, lang: Language, tests_dir: Path, time_limit_s: float,
          memory_limit_kb: int, sandbox_factory: Callable, checker: str = "token",
          stop_on_first_fail: bool = True,
          on_progress: Callable[[TestResult], None] | None = None) -> JudgeResult:
    tests = discover_tests(tests_dir)
    check = CHECKERS[checker]

    # 1. Compile in its own box and keep the resulting files.
    with sandbox_factory() as box:
        box.put(lang.source_name, source)
        if lang.compile_cmd:
            res = box.run(lang.compile_cmd, COMPILE_LIMITS, stdout="compile.out", stderr="compile.err")
            log = (box.read("compile.out") + box.read("compile.err"))[:MAX_COMPILE_OUTPUT]
            if res.status != sb.OK:
                if res.status == sb.TO:
                    log += b"\n[compilation time limit exceeded]"
                return JudgeResult("CE", compile_output=log.decode("utf-8", "replace"))
        artifacts = box.snapshot()

    run_limits = sb.Limits(time_s=time_limit_s, wall_s=time_limit_s * 3 + 1,
                           memory_kb=memory_limit_kb, processes=lang.run_processes)
    result = JudgeResult("AC")

    # 2. Each test gets a clean box: files a previous run wrote cannot leak.
    for idx, inp, ans in tests:
        with sandbox_factory() as box:
            for name, (data, is_exec) in artifacts.items():
                if not name.startswith("compile."):
                    box.put(name, data, executable=is_exec)
            box.put("input.txt", inp.read_bytes())
            res = box.run(lang.run_cmd, run_limits, stdin="input.txt",
                          stdout="output.txt", stderr="stderr.txt")
            verdict = classify(res, memory_limit_kb)
            if verdict is None:
                ok, message = check(box.read("output.txt"), ans.read_bytes())
                verdict = "AC" if ok else "WA"
            else:
                message = res.message or (f"signal {res.signal}" if res.signal else
                                          f"exit code {res.exit_code}" if res.exit_code else "")

        tr = TestResult(idx, verdict, res.time_s, res.memory_kb, message)
        result.tests.append(tr)
        result.time_s = max(result.time_s, res.time_s)
        result.memory_kb = max(result.memory_kb, res.memory_kb)
        if on_progress:
            on_progress(tr)
        if verdict != "AC":
            if result.verdict == "AC":
                result.verdict = verdict   # first failure decides
            if stop_on_first_fail:
                break
    return result
