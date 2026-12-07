"""Send a source file to the judge service and print the verdict.

    python3 submit.py SOLUTION PROBLEM [--url http://127.0.0.1:8000] [--all]

Uses only the standard library, so it runs without the venv.
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

EXT = {".cpp": "cpp", ".cc": "cpp", ".py": "py"}

ap = argparse.ArgumentParser()
ap.add_argument("solution", type=Path)
ap.add_argument("problem")
ap.add_argument("--url", default="http://127.0.0.1:8000")
ap.add_argument("--lang")
ap.add_argument("--all", action="store_true", help="run every test")
args = ap.parse_args()

body = json.dumps({
    "problem": args.problem,
    "language": args.lang or EXT.get(args.solution.suffix, "cpp"),
    "source": args.solution.read_text(),
    "run_all_tests": args.all,
}).encode()
req = urllib.request.Request(f"{args.url}/judge", data=body,
                             headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=120) as resp:
        res = json.load(resp)
except urllib.error.HTTPError as e:
    sys.exit(f"HTTP {e.code}: {e.read().decode()}")
except urllib.error.URLError as e:
    sys.exit(f"cannot reach {args.url}: {e.reason} (is uvicorn running?)")

for t in res["tests"]:
    print(f"  test {t['index']:>3}  {t['verdict']:<4} {t['time_ms']:>6} ms "
          f"{t['memory_kb'] / 1024:7.1f} MB  {t['message']}")
if res["compile_output"]:
    print(res["compile_output"].rstrip())
print(f"verdict: {res['verdict']}  time {res['time_ms']} ms  memory {res['memory_kb'] / 1024:.1f} MB")
sys.exit(0 if res["verdict"] == "AC" else 1)
