"""Sandboxes: run one command with CPU-time, wall-time, memory and output limits.

IsolateSandbox  - production. Wraps the IOI `isolate` sandbox.
LocalSandbox    - DEVELOPMENT ONLY. Plain subprocess + rlimits, no isolation.
                  Use it only to run your own test solutions.

Both expose the same interface, so the runner does not care which one it gets:

    with sandbox_factory() as box:
        box.put("main.cpp", data)
        res = box.run(cmd, limits, stdin="input.txt", stdout="output.txt")
        out = box.read("output.txt")
"""
from __future__ import annotations

import math
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

# RunResult.status values
OK = "OK"      # exited with code 0
TO = "TO"      # CPU or wall time limit exceeded
RE = "RE"      # non-zero exit code
SG = "SG"      # killed by a signal (segfault, abort, ...)
OOM = "OOM"    # killed by the cgroup memory limit
OLE = "OLE"    # output file size limit exceeded (SIGXFSZ)
XX = "XX"      # sandbox / internal error


@dataclass
class Limits:
    time_s: float           # CPU time limit
    wall_s: float           # wall-clock limit (catches sleep / blocked reads)
    memory_kb: int          # memory limit
    processes: int = 1      # max processes/threads
    output_kb: int = 64 * 1024  # max size of any file the program writes


@dataclass
class RunResult:
    status: str
    time_s: float = 0.0
    wall_s: float = 0.0
    memory_kb: int = 0
    exit_code: int | None = None
    signal: int | None = None
    message: str = ""


# ---------------------------------------------------------------- isolate

def parse_isolate_meta(text: str, isolate_returncode: int = 0) -> RunResult:
    """Turn isolate's --meta file into a RunResult."""
    meta: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()

    exitsig = int(meta["exitsig"]) if "exitsig" in meta else None
    exitcode = int(meta["exitcode"]) if "exitcode" in meta else None
    code = meta.get("status")

    if isolate_returncode >= 2 or code == "XX":
        status = XX
    elif meta.get("cg-oom-killed"):
        status = OOM
    elif code == "TO":
        status = TO
    elif code == "SG":
        status = OLE if exitsig == signal.SIGXFSZ else SG
    elif code == "RE":
        status = RE
    else:
        status = OK

    return RunResult(
        status=status,
        time_s=float(meta.get("time", 0) or 0),
        wall_s=float(meta.get("time-wall", 0) or 0),
        # cg-mem is exact (cgroup peak); max-rss is the fallback without --cg
        memory_kb=int(meta.get("cg-mem") or meta.get("max-rss") or 0),
        exit_code=exitcode,
        signal=exitsig,
        message=meta.get("message", ""),
    )


class IsolateSandbox:
    """One isolate box. Use box_id = worker slot so parallel runs never collide.

    cgroups=True needs cgroup v2 and isolate's cg setup (isolate-cg-keeper or
    systemd unit). cgroups=False falls back to address-space limits, which
    are less accurate for memory; fine for local development.
    """

    def __init__(self, box_id: int = 0, cgroups: bool = True, isolate_bin: str = "isolate"):
        self.box_id = box_id
        self.cgroups = cgroups
        self.bin = isolate_bin
        self.dir: Path | None = None

    def _cmd(self, *args: str) -> list[str]:
        base = [self.bin, f"--box-id={self.box_id}"]
        if self.cgroups:
            base.append("--cg")
        return base + list(args)

    def __enter__(self) -> "IsolateSandbox":
        subprocess.run(self._cmd("--cleanup"), capture_output=True)  # stale box
        out = subprocess.run(self._cmd("--init"), capture_output=True, text=True)
        if out.returncode != 0:
            raise RuntimeError(f"isolate --init failed (exit {out.returncode}): "
                               f"{(out.stderr or out.stdout).strip()}")
        self.dir = Path(out.stdout.strip()) / "box"
        return self

    def __exit__(self, *exc) -> None:
        subprocess.run(self._cmd("--cleanup"), capture_output=True)

    def build_run_args(self, cmd: list[str], limits: Limits, meta_path: str,
                       stdin: str | None = None, stdout: str | None = None,
                       stderr: str | None = None) -> list[str]:
        args = [
            f"--meta={meta_path}",
            f"--time={limits.time_s:g}",
            f"--wall-time={limits.wall_s:g}",
            "--extra-time=0.5",
            f"--processes={limits.processes}",
            f"--fsize={limits.output_kb}",
            "--env=PATH=/usr/local/bin:/usr/bin:/bin",
        ]
        if self.cgroups:
            args.append(f"--cg-mem={limits.memory_kb}")
        else:
            # Address-space limit with headroom; the runner compares max-rss
            # against the real limit to decide MLE.
            args.append(f"--mem={limits.memory_kb * 2}")
        if stdin:
            args.append(f"--stdin={stdin}")
        if stdout:
            args.append(f"--stdout={stdout}")
        if stderr:
            args.append(f"--stderr={stderr}")
        return self._cmd(*args, "--run", "--", *cmd)

    def put(self, name: str, data: bytes, executable: bool = False) -> None:
        p = self.dir / name
        p.write_bytes(data)
        p.chmod(0o755 if executable else 0o644)

    def read(self, name: str, limit: int = 64 * 1024 * 1024) -> bytes:
        p = self.dir / name
        if not p.exists():
            return b""
        with p.open("rb") as f:
            return f.read(limit)

    def snapshot(self) -> dict[str, tuple[bytes, bool]]:
        """All top-level files in the box (e.g. the compiled binary)."""
        return {p.name: (p.read_bytes(), os.access(p, os.X_OK))
                for p in self.dir.iterdir() if p.is_file()}

    def run(self, cmd: list[str], limits: Limits, stdin: str | None = None,
            stdout: str | None = None, stderr: str | None = None) -> RunResult:
        with tempfile.NamedTemporaryFile("r", suffix=".meta") as meta:
            args = self.build_run_args(cmd, limits, meta.name, stdin, stdout, stderr)
            proc = subprocess.run(args, capture_output=True, text=True)
            res = parse_isolate_meta(Path(meta.name).read_text(), proc.returncode)
            if res.status == XX and not res.message:
                res.message = proc.stderr.strip()[:500]
            return res


# ------------------------------------------------------------ local (dev)

PRLIMIT = shutil.which("prlimit") or "/usr/bin/prlimit"  # from util-linux


class LocalSandbox:
    """DEVELOPMENT ONLY: no filesystem, network or process isolation.

    Enforces CPU time (RLIMIT_CPU + measured rusage), wall time (timer kill),
    output size (RLIMIT_FSIZE) and an address-space cap of 2x the memory
    limit; the runner decides MLE from peak RSS, like isolate without --cg.

    Memory numbers carry a ~15-20 MB baseline: the child starts as a copy of
    this Python process, and the kernel's peak-RSS counter keeps that across
    exec. Good enough to catch real MLEs in development; isolate reports the
    program's true usage.
    """

    def __init__(self):
        self.dir: Path | None = None

    def __enter__(self) -> "LocalSandbox":
        self.dir = Path(tempfile.mkdtemp(prefix="ojbox-"))
        return self

    def __exit__(self, *exc) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    put = IsolateSandbox.put
    read = IsolateSandbox.read
    snapshot = IsolateSandbox.snapshot

    def run(self, cmd: list[str], limits: Limits, stdin: str | None = None,
            stdout: str | None = None, stderr: str | None = None) -> RunResult:
        # Limits are applied by the tiny `prlimit` binary rather than a Python
        # preexec_fn: a forked Python child would add ~12 MB to the peak RSS
        # that wait4() reports, and preexec_fn also forces a slow fork().
        cpu = math.ceil(limits.time_s + 0.5)
        mem = limits.memory_kb * 1024 * 2
        fsz = limits.output_kb * 1024
        wrapped = [PRLIMIT, f"--cpu={cpu}:{cpu + 1}", f"--as={mem}", f"--fsize={fsz}",
                   "--core=0", "--", *cmd]

        def opener(name: str | None, mode: str):
            return open(self.dir / name, mode) if name else open(os.devnull, mode)

        killed = threading.Event()
        with opener(stdin, "rb") as fin, opener(stdout, "wb") as fout, opener(stderr, "wb") as ferr:
            start = time.monotonic()
            try:
                proc = subprocess.Popen(wrapped, cwd=self.dir, stdin=fin, stdout=fout, stderr=ferr,
                                        start_new_session=True,
                                        env={"PATH": "/usr/local/bin:/usr/bin:/bin"})
            except OSError as e:
                return RunResult(status=XX, message=str(e))

            def kill() -> None:
                killed.set()
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

            timer = threading.Timer(limits.wall_s, kill)
            timer.start()
            _, status, ru = os.wait4(proc.pid, 0)
            wall = time.monotonic() - start
            timer.cancel()
            proc.returncode = status  # already reaped; stop Popen waiting again
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # stray children
            except ProcessLookupError:
                pass

        cpu = ru.ru_utime + ru.ru_stime
        res = RunResult(status=OK, time_s=round(cpu, 3), wall_s=round(wall, 3),
                        memory_kb=ru.ru_maxrss)
        if os.WIFSIGNALED(status):
            res.signal = os.WTERMSIG(status)
            if killed.is_set() or cpu > limits.time_s or res.signal == signal.SIGXCPU:
                res.status = TO
            elif res.signal == signal.SIGXFSZ:
                res.status = OLE
            else:
                res.status = SG
        else:
            res.exit_code = os.WEXITSTATUS(status)
            if cpu > limits.time_s or killed.is_set():
                res.status = TO
            elif res.exit_code != 0:
                res.status = RE
        return res
