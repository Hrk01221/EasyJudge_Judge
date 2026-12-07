# Easy Judge

An online judge in the style of Codeforces: submit code, it runs in a sandbox
against hidden tests and returns a verdict (AC, WA, TLE, MLE, RE, OLE, CE).

```
client ──POST /submissions──▶ FastAPI ──row──▶ PostgreSQL
                                 └──id──▶ Redis stream ──▶ worker(s) ──▶ isolate sandbox
client ◀─GET /submissions/{id}── FastAPI ◀──── verdict saved by the worker
```

- **API** (FastAPI) stores submissions and never runs user code.
- **Workers** take jobs from a Redis stream, compile and run the code inside
  [isolate](https://github.com/ioi/isolate) (the IOI contest sandbox), and save the verdict.
- If a worker crashes mid-judge, another worker picks the job up after 60 s.

This guide takes a fresh Linux machine to a running judge in about 20 minutes.
Commands are for **Ubuntu 22.04+ / Debian 12+**. Other distributions work too;
install the equivalent packages.

---

## Contents

1. [Requirements](#1-requirements)
2. [Install system packages](#2-install-system-packages)
3. [Install the isolate sandbox](#3-install-the-isolate-sandbox)
4. [Set up PostgreSQL and Redis](#4-set-up-postgresql-and-redis)
5. [Set up the project](#5-set-up-the-project)
6. [Run the judge](#6-run-the-judge)
7. [Optional: exact memory limits with cgroups](#7-optional-exact-memory-limits-with-cgroups)
8. [Adding problems](#8-adding-problems)
9. [Configuration](#9-configuration)
10. [Project layout](#10-project-layout)
11. [Troubleshooting](#11-troubleshooting)

---

## 1. Requirements

| Need | Why |
| --- | --- |
| Linux (x86-64), or Windows with WSL2 | isolate uses Linux kernel features. It cannot run on Windows or macOS directly |
| A user with `sudo` | To install packages and isolate |
| ~1 GB free disk | Compilers, databases, Python packages |

**On Windows**, install WSL2 first. In PowerShell as Administrator:

```powershell
wsl --update
wsl --install -d Ubuntu
```

Reboot, open **Ubuntu** from the Start menu, create a user, then follow this
guide inside Ubuntu. Keep the project in your Linux home folder (`~`), **not**
under `/mnt/c/...`: the Windows drive is slow and breaks file permissions the
sandbox depends on. Check you are on WSL **2** with `wsl -l -v` in PowerShell.

All commands below run in the Linux terminal (prompt like `you@machine:~$`),
not in PowerShell.

---

## 2. Install system packages

```bash
sudo apt update
sudo apt install -y \
    git build-essential pkg-config \
    python3 python3-venv python3-pip \
    libcap-dev libsystemd-dev libseccomp-dev \
    postgresql redis-server
```

| Packages | Used for |
| --- | --- |
| `build-essential` | `gcc`/`g++`: compiles isolate and C++ submissions |
| `python3`, `python3-venv` | Runs the judge; also judges Python submissions |
| `libcap-dev`, `libsystemd-dev`, `libseccomp-dev`, `pkg-config` | Needed to build isolate |
| `postgresql`, `redis-server` | Database and job queue |

If `apt` says *"Could not get lock /var/lib/dpkg/lock-frontend … held by
unattended-upgr"*, Ubuntu is installing updates in the background. Wait a few
minutes and it continues on its own. Do not delete the lock files.

---

## 3. Install the isolate sandbox

### 3.1 Build and install

```bash
cd ~
git clone https://github.com/ioi/isolate.git
cd isolate
make isolate
sudo make install
```

### 3.2 Create the `isolate` user and its ID range

isolate 2.x runs each sandbox as a separate user ID taken from a range
assigned to a user named `isolate`. Create that user and give it 1000 IDs
(one per sandbox):

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin isolate
sudo usermod --add-subuids 200000-200999 --add-subgids 200000-200999 isolate
```

If `200000-200999` overlaps another entry in `/etc/subuid` (check with
`cat /etc/subuid`), pick a free range, e.g. `300000-300999`.

### 3.3 Check it works

```bash
isolate --box-id=0 --init        # prints /var/local/lib/isolate/0
isolate --box-id=0 --cleanup
```

isolate is installed setuid root, so it works without `sudo`.

`sudo isolate-check-environment` lists tuning tips (swap, SMT, address-space
randomisation, transparent hugepages). They only affect **timing precision**.
Ignore them on a development machine. Apply them on a dedicated judge server.
On WSL they reset at every restart anyway.

---

## 4. Set up PostgreSQL and Redis

### 4.1 Start both services

On a normal Linux install (systemd):

```bash
sudo systemctl enable --now postgresql redis-server
```

On WSL, if that fails with *"System has not been booted with systemd"*:

```bash
sudo service postgresql start
sudo service redis-server start
```

On WSL, run these two `service` commands again after every WSL or Windows restart.

Check:

```bash
redis-cli ping                                            # PONG
sudo -u postgres psql -P pager=off -c "SELECT version();" # PostgreSQL 1x.x ...
```

### 4.2 Create the database user and databases

```bash
sudo -u postgres psql -c "CREATE USER oj WITH PASSWORD 'oj';"
sudo -u postgres psql -c "CREATE DATABASE oj OWNER oj;"
sudo -u postgres psql -c "CREATE DATABASE oj_test OWNER oj;"
```

- `oj`: the judge's data.
- `oj_test`: used only by the automated tests, which wipe it on every run.

The password `oj` is fine on your own machine. On a server, choose a real
password and set `OJ_DATABASE_URL` (see [Configuration](#9-configuration)).

---

## 5. Set up the project

```bash
cd ~
git clone https://github.com/hrk01221/EasyJudge_Judge.git oj
cd ~/oj/worker

python3 -m venv .venv            # private Python environment for this project
source .venv/bin/activate        # prompt now starts with (.venv)
pip install -r requirements.txt

python3 -m judge.db              # creates the tables
python3 -m pytest -q tests       # expect: 18 passed
```

**Every new terminal** needs this before running project commands:

```bash
cd ~/oj/worker && source .venv/bin/activate
```

### 5.1 Check the sandbox catches every verdict

```bash
for f in ac.cpp ac.py wa.cpp tle.cpp mle.cpp re.cpp re.py ole.cpp ce.cpp; do
  python3 -m judge.cli run ../problems/aplusb/solutions/$f ../problems/aplusb --sandbox isolate-nocg \
    | tail -1 | sed "s/^/$f: /"
done
```

Expected, in order: **AC, AC, WA, TLE, MLE, RE, RE, OLE, CE**.

---

## 6. Run the judge

Open three terminals. Run `cd ~/oj/worker && source .venv/bin/activate` in each.

**Terminal 1: API**

```bash
uvicorn judge.server:app --port 8000
```

**Terminal 2: worker**

```bash
python3 -m judge.worker --box-id 0
```

Each worker judges one submission at a time. To judge more in parallel, start
more workers, each with its own `--box-id` (1, 2, …). Use at most one per CPU
core.

**Terminal 3: submit something**

```bash
python3 submit.py ../problems/aplusb/solutions/ac.cpp aplusb
```

```
submission #1 QUEUED
submission #1 RUNNING
submission #1 DONE
  test   1  AC        2 ms     3.9 MB  ok, 1 tokens
  ...
verdict: AC  time 2 ms  memory 3.9 MB
```

### In the browser

- http://localhost:8000/docs: interactive API. Open `POST /submissions`,
  click **Try it out**, paste code, click **Execute**, then fetch the result
  with `GET /submissions/{id}`.
- http://localhost:8000/health: how many jobs are waiting or in progress, and
  how many workers are connected.

On WSL, these `localhost` links work from your Windows browser.

### API summary

| Method | Path | Does |
| --- | --- | --- |
| POST | `/submissions` | Queue `{problem, language, source}`. Returns 202 + id immediately |
| GET | `/submissions/{id}` | Status (`QUEUED` → `RUNNING` → `DONE`), verdict, per-test results, source |
| GET | `/submissions?problem=&limit=` | Latest submissions, newest first |
| GET | `/problems` | Available problems and their limits |
| GET | `/health` | Queue and worker stats |

Languages: `cpp` (g++ -O2 -std=c++20) and `py` (Python 3).

Stop a worker with **Ctrl+C**. It finishes the current submission first.
Anything submitted while no worker runs stays `QUEUED` and is judged once a
worker starts.

---

## 7. Optional: exact memory limits with cgroups

By default (`isolate-nocg`) memory is limited by address space and MLE is
judged from peak RSS. That is accurate enough for development.
`--sandbox isolate` uses Linux cgroups v2 for exact accounting. Use it on a
production server.

1. **Check cgroups v2 is active:**

   ```bash
   stat -fc %T /sys/fs/cgroup       # must print: cgroup2fs
   ```

   On WSL it usually isn't. In PowerShell, create or edit
   `%UserProfile%\.wslconfig`:

   ```ini
   [wsl2]
   kernelCommandLine = cgroup_no_v1=all
   ```

   Also make sure `/etc/wsl.conf` in Ubuntu contains:

   ```ini
   [boot]
   systemd=true
   ```

   Then run `wsl --shutdown` in PowerShell and reopen Ubuntu. This affects all
   WSL distros. If it breaks something else (e.g. Docker Desktop), remove the
   line and keep using `isolate-nocg`.

2. **Start isolate's cgroup service** (installed by `make install`):

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now isolate.service
   isolate --cg --box-id=0 --init && isolate --cg --box-id=0 --cleanup
   ```

   If this differs on your version, follow the cgroup section of
   [isolate's README](https://github.com/ioi/isolate).

3. **Use it:**

   ```bash
   export OJ_SANDBOX=isolate        # or put this in ~/.bashrc
   python3 -m judge.worker --box-id 0
   ```

Swap without swap accounting can let programs exceed the memory limit in
cgroup mode. On a judge server, disable swap (`sudo swapoff -a`).

---

## 8. Adding problems

Problems are folders under `problems/`. The folder name is the problem's id
(lowercase letters, digits, `-`, `_`).

```
problems/
└── my-problem/
    ├── problem.json
    └── tests/
        ├── 1.in   1.ans
        ├── 2.in   2.ans
        └── ...
```

`problem.json`:

```json
{
  "title": "My Problem",
  "time_limit_ms": 2000,
  "memory_limit_mb": 256,
  "checker": "token"
}
```

| `checker` | Accepts when |
| --- | --- |
| `token` (default) | Output tokens equal the answer's tokens. Spacing and line endings are ignored |
| `float` | Numbers match within 1e-6 absolute or relative error |

Tests run in numeric order and judging stops at the first failure.
New problems are picked up immediately; no restart needed.

Test a problem from the command line, without the API:

```bash
python3 -m judge.cli run path/to/solution.cpp ../problems/my-problem --sandbox isolate-nocg
```

---

## 9. Configuration

Set these as environment variables before starting the API or workers.

| Variable | Default | Meaning |
| --- | --- | --- |
| `OJ_DATABASE_URL` | `postgresql+psycopg://oj:oj@localhost/oj` | PostgreSQL connection |
| `OJ_REDIS_URL` | `redis://localhost:6379/0` | Redis connection |
| `OJ_SANDBOX` | `isolate-nocg` | `isolate` (cgroups), `isolate-nocg`, or `local` |
| `OJ_PROBLEMS_DIR` | `../problems` | Where problem folders live |

`local` runs code with **no isolation at all**. It exists only for running the
tests on machines without isolate. Never use it for code you didn't write.

---

## 10. Project layout

```
oj/
├── README.md
├── problems/
│   └── aplusb/                 # sample problem
│       ├── problem.json
│       ├── tests/              # 1.in/1.ans ... 4.in/4.ans
│       └── solutions/          # one solution per verdict: ac, wa, tle, mle, re, ole, ce
└── worker/
    ├── requirements.txt
    ├── submit.py               # command-line client
    ├── judge/
    │   ├── sandbox.py          # isolate wrapper (+ local dev mode)
    │   ├── runner.py           # compile once, run each test in a fresh box, verdicts
    │   ├── checkers.py         # output comparison
    │   ├── languages.py        # compile/run commands per language
    │   ├── cli.py              # judge one file without the API
    │   ├── config.py           # settings from environment variables
    │   ├── db.py               # PostgreSQL models  (python3 -m judge.db)
    │   ├── jobs.py             # Redis stream queue
    │   ├── problems.py         # reads problems/ folders
    │   ├── worker.py           # judge worker       (python3 -m judge.worker)
    │   └── server.py           # FastAPI app        (uvicorn judge.server:app)
    └── tests/                  # pytest suite
```

---

## 11. Troubleshooting

| Problem | Fix |
| --- | --- |
| `fatal error: seccomp.h: No such file or directory` while building isolate | `sudo apt install libseccomp-dev`, then `make isolate` again |
| `User isolate not found in /etc/subuid` | Do [step 3.2](#32-create-the-isolate-user-and-its-id-range) |
| `isolate --init failed (exit 2)` | Run `isolate --box-id=0 --init` by hand. Its message names the cause |
| `ModuleNotFoundError: No module named 'judge'` | You're not in `~/oj/worker`. `cd` there first |
| `ModuleNotFoundError: No module named 'fastapi'` (or `sqlalchemy`, `redis`) | Activate the venv: `source .venv/bin/activate` |
| `Connection refused` on port 5432 or 6379 | Databases not running. Start them ([step 4.1](#41-start-both-services)). On WSL this is needed after every restart |
| `password authentication failed for user "oj"` | Redo [step 4.2](#42-create-the-database-user-and-databases), or fix `OJ_DATABASE_URL` |
| `relation "submissions" does not exist` | `python3 -m judge.db` |
| Submission stays `QUEUED` forever | No worker running. Start `python3 -m judge.worker --box-id 0` |
| `address already in use` on port 8000 | Another uvicorn is running. Stop it, or use `--port 8001` |
| `psql` shows `(END)` and seems stuck | It's a pager. Press `q`. Use `-P pager=off` to avoid it |
| `sudo: command not found` in PowerShell | Linux commands go in Ubuntu. Type `wsl` first |
| Every verdict is `IE` | Read the worker terminal. It logs the exact error |
| Memory shows ~17–70 MB for a tiny program | You're on `OJ_SANDBOX=local`, which counts the Python parent process. isolate reports real numbers |
| Times are noisy (a 1 ms program shows 5 ms) | Normal on laptops and WSL. Use a dedicated server and the `isolate-check-environment` tips for stable timing |
