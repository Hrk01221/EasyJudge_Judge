"""Command-line client for the judge API (standard library only).

    python3 submit.py login HANDLE              # asks for the password, saves a token
    python3 submit.py SOLUTION PROBLEM          # submit and wait for the verdict
    python3 submit.py register HANDLE EMAIL     # create an account

Options: --url http://127.0.0.1:8000 (or env OJ_URL)
The token is stored in ~/.config/easyjudge/token (readable only by you).
"""
import argparse
import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

EXT = {".cpp": "cpp", ".cc": "cpp", ".py": "py"}
TOKEN_FILE = Path.home() / ".config" / "easyjudge" / "token"


def call(url, method, path, body=None, form=None, token=None):
    headers = {}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{url}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        detail = e.read().decode()
        try:
            detail = json.loads(detail)["detail"]
        except (ValueError, KeyError, TypeError):
            pass
        if e.code == 401:
            sys.exit(f"not logged in ({detail}). Run: python3 submit.py login HANDLE")
        sys.exit(f"HTTP {e.code}: {detail}")
    except urllib.error.URLError as e:
        sys.exit(f"cannot reach {url}: {e.reason} (is uvicorn running?)")


def cmd_register(url, handle, email):
    password = getpass.getpass("choose a password (min 8 chars): ")
    user = call(url, "POST", "/auth/register",
                body={"handle": handle, "email": email, "password": password})
    print(f"registered {user['handle']}. Now: python3 submit.py login {handle}")


def cmd_login(url, handle):
    password = getpass.getpass(f"password for {handle}: ")
    res = call(url, "POST", "/auth/login", form={"username": handle, "password": password})
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(res["access_token"])
    TOKEN_FILE.chmod(0o600)
    print(f"logged in as {res['user']['handle']} ({res['user']['role']})")


def cmd_submit(url, solution: Path, problem, lang, timeout):
    if not TOKEN_FILE.exists():
        sys.exit("not logged in. Run: python3 submit.py login HANDLE")
    token = TOKEN_FILE.read_text().strip()
    sub = call(url, "POST", "/submissions", token=token, body={
        "problem": problem,
        "language": lang or EXT.get(solution.suffix, "cpp"),
        "source": solution.read_text(),
    })
    print(f"submission #{sub['id']} {sub['status']}")
    deadline, last = time.monotonic() + timeout, sub["status"]
    while sub["status"] != "DONE":
        if time.monotonic() > deadline:
            sys.exit(f"still {sub['status']} after {timeout:.0f} s. Is a worker running? "
                     f"(python3 -m judge.worker)")
        time.sleep(0.3)
        sub = call(url, "GET", f"/submissions/{sub['id']}", token=token)
        if sub["status"] != last:
            print(f"submission #{sub['id']} {sub['status']}")
            last = sub["status"]
    for t in sub["tests"]:
        print(f"  test {t['index']:>3}  {t['verdict']:<4} {t['time_ms']:>6} ms "
              f"{t['memory_kb'] / 1024:7.1f} MB  {t['message']}")
    if sub["compile_output"]:
        print(sub["compile_output"].rstrip())
    print(f"verdict: {sub['verdict']}  time {sub['time_ms']} ms  memory {sub['memory_kb'] / 1024:.1f} MB")
    return 0 if sub["verdict"] == "AC" else 1


def main():
    argv = sys.argv[1:]
    url_default = os.environ.get("OJ_URL", "http://127.0.0.1:8000")
    if argv and argv[0] in ("login", "register"):
        ap = argparse.ArgumentParser(prog=f"submit.py {argv[0]}")
        ap.add_argument("handle")
        if argv[0] == "register":
            ap.add_argument("email")
        ap.add_argument("--url", default=url_default)
        a = ap.parse_args(argv[1:])
        if argv[0] == "login":
            cmd_login(a.url, a.handle)
        else:
            cmd_register(a.url, a.handle, a.email)
        return 0
    ap = argparse.ArgumentParser(prog="submit.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("solution", type=Path)
    ap.add_argument("problem")
    ap.add_argument("--url", default=url_default)
    ap.add_argument("--lang")
    ap.add_argument("--timeout", type=float, default=120)
    a = ap.parse_args(argv)
    return cmd_submit(a.url, a.solution, a.problem, a.lang, a.timeout)


if __name__ == "__main__":
    sys.exit(main())
