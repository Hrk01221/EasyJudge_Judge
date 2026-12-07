"""Submit a source file and wait for the verdict.

    python3 submit.py SOLUTION PROBLEM [--url http://127.0.0.1:8000]

Uses only the standard library, so it runs without the venv.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

EXT = {".cpp": "cpp", ".cc": "cpp", ".py": "py"}

ap = argparse.ArgumentParser()
ap.add_argument("solution", type=Path)
ap.add_argument("problem")
ap.add_argument("--url", default="http://127.0.0.1:8000")
ap.add_argument("--lang")
ap.add_argument("--timeout", type=float, default=120, help="seconds to wait for the verdict")
args = ap.parse_args()


def call(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{args.url}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code}: {e.read().decode()}")
    except urllib.error.URLError as e:
        sys.exit(f"cannot reach {args.url}: {e.reason} (is uvicorn running?)")


sub = call("POST", "/submissions", {
    "problem": args.problem,
    "language": args.lang or EXT.get(args.solution.suffix, "cpp"),
    "source": args.solution.read_text(),
})
print(f"submission #{sub['id']} {sub['status']}")

deadline = time.monotonic() + args.timeout
last = sub["status"]
while sub["status"] != "DONE":
    if time.monotonic() > deadline:
        sys.exit(f"still {sub['status']} after {args.timeout:.0f} s. Is a worker running? "
                 f"(python3 -m judge.worker)")
    time.sleep(0.3)
    sub = call("GET", f"/submissions/{sub['id']}")
    if sub["status"] != last:
        print(f"submission #{sub['id']} {sub['status']}")
        last = sub["status"]

for t in sub["tests"]:
    print(f"  test {t['index']:>3}  {t['verdict']:<4} {t['time_ms']:>6} ms "
          f"{t['memory_kb'] / 1024:7.1f} MB  {t['message']}")
if sub["compile_output"]:
    print(sub["compile_output"].rstrip())
print(f"verdict: {sub['verdict']}  time {sub['time_ms']} ms  memory {sub['memory_kb'] / 1024:.1f} MB")
sys.exit(0 if sub["verdict"] == "AC" else 1)
