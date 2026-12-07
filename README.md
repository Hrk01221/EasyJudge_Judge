# Easy Judge

An online judge in the style of Codeforces: submit code, it runs in a sandbox
against hidden tests and returns a verdict (AC, WA, TLE, MLE, RE, OLE, CE).

```
client ──POST /submissions──▶ FastAPI ──row──▶ PostgreSQL
                                 └──id──▶ Redis stream ──▶ worker(s) ──▶ isolate sandbox
client ◀──── /ws live events ─── FastAPI ◀── Redis pub/sub ◀── progress, verdict
client ◀─GET /submissions/{id}── FastAPI ◀──── verdict saved by the worker
```

- **API** (FastAPI): accounts and login, problems, submissions. It never runs user code.
- **Workers** take jobs from a Redis stream, compile and run the code inside
  [isolate](https://github.com/ioi/isolate) (the IOI contest sandbox), save the
  verdict, and stream progress ("test 3 passed") to the user's browser over a WebSocket.
- If a worker crashes mid-judge, another worker picks the job up after 60 s.
- Admins create problems and upload test zips through the API.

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
```

**Every new terminal** needs this before running project commands:

```bash
cd ~/oj/worker && source .venv/bin/activate
```

### 5.1 Settings file

```bash
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Open `.env` and replace `change-me` after `OJ_SECRET_KEY=` with the random
string you just printed. The key signs login tokens: anyone who knows it can log
in as anyone. Never commit `.env` (it is in `.gitignore`).

### 5.2 Create the tables, an admin and the sample problem

```bash
alembic upgrade head                                          # creates/updates the tables
python3 -m judge.manage create-admin admin you@example.com    # asks for a password
python3 -m judge.manage import-problem ../problems/aplusb --public
python3 -m pytest -q tests                                    # expect: 37 passed
```

`alembic upgrade head` is also how you apply schema changes after pulling new
code. Run it again whenever the `migrations/versions/` folder changes.

### 5.3 Check the sandbox catches every verdict

```bash
for f in ac.cpp ac.py wa.cpp tle.cpp mle.cpp re.cpp re.py ole.cpp ce.cpp; do
  python3 -m judge.cli run ../problems/aplusb/solutions/$f ../problems/aplusb --sandbox isolate-nocg \
    | tail -1 | sed "s/^/$f: /"
done
```

Expected, in order: **AC, AC, WA, TLE, MLE, RE, RE, OLE, CE**.

---

## 6. Run the judge

### Quick start: one command

```bash
cd ~/oj/worker
./dev.sh          # databases (if stopped) + migrations + API + 1 worker
./dev.sh 2        # same, with 2 workers
```

Logs from the API and each worker appear in that terminal, tagged by colour.
**Ctrl+C** stops the API and workers; workers finish the current submission
first. Use a second terminal for `submit.py`.

### Or step by step, in separate terminals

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

**Terminal 3: log in and submit**

```bash
python3 submit.py register alice alice@example.com    # once: create a normal account
python3 submit.py login alice                          # saves a token for 24 h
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

Normal users may submit once every 5 s (`OJ_SUBMIT_COOLDOWN_S`); admins are exempt.

### In the browser

- http://localhost:8000/docs: interactive API. Click **Authorize** (top right),
  enter your handle and password, then try any endpoint with **Try it out**.
- http://localhost:8000/health: how many jobs are waiting or in progress, and
  how many workers are connected.

On WSL, these `localhost` links work from your Windows browser.

### API summary

| Method | Path | Who | Does |
| --- | --- | --- | --- |
| POST | `/auth/register` | anyone | `{handle, email, password}` → account |
| POST | `/auth/login` | anyone | Form `username` (handle or email), `password` → `{access_token}` |
| GET | `/auth/me` | logged in | Your account |
| GET | `/problems` | anyone | Public problems (admins also see hidden ones) |
| GET | `/problems/{slug}` | anyone | Statement (Markdown), limits, sample tests |
| PUT | `/problems/{slug}` | admin | Create or update `{title, statement_md, time_limit_ms, memory_limit_mb, checker, sample_count, is_public}` |
| POST | `/problems/{slug}/tests` | admin | Upload a zip of `1.in, 1.ans, 2.in, …`; replaces the tests |
| POST | `/submissions` | logged in | Queue `{problem, language, source}` → 202 + id immediately |
| GET | `/submissions/{id}` | anyone | Status, verdict, per-test results. Source and compiler output only for the author and admins |
| GET | `/submissions?problem=&user=&before=&limit=` | anyone | Newest first. Page with `before=<last id>` |
| WS | `/ws?token=<access_token>` | logged in | Live events for your own submissions |
| GET | `/health` | anyone | Queue and worker stats |

Send the token as `Authorization: Bearer <access_token>`. Tokens last 24 h
(`OJ_TOKEN_TTL_HOURS`).

Languages: `cpp` (g++ -O2 -std=c++20) and `py` (Python 3).

**What others can see.** A submission's source and compiler output are
visible only to its author and admins. Checker messages such as
*"expected '42', found '41'"* are shown only for sample tests, because for
hidden tests they would reveal the answers. Admins see all of them.

### Live updates (WebSocket)

Connect to `ws://localhost:8000/ws?token=<access_token>`. Browsers can't send
headers on WebSockets, so the token goes in the URL. You receive events for
your own submissions only:

```json
{"type": "submission.update", "id": 12, "status": "RUNNING", "test": null}
{"type": "submission.update", "id": 12, "status": "RUNNING", "test": 3, "test_verdict": "AC"}
{"type": "submission.final",  "id": 12, "status": "DONE", "verdict": "WA", "time_ms": 15, "memory_kb": 3900}
```

Events are best-effort. If the connection drops, fetch `GET /submissions/{id}`
for the final state.

### Calling the API from a frontend

The API allows browser requests from `http://localhost:5173` (Vite's dev
server). Add other origins to `OJ_CORS_ORIGINS` in `.env`, comma-separated.
Generate TypeScript types for the frontend from the live schema:

```bash
npx openapi-typescript http://localhost:8000/openapi.json -o src/api/schema.d.ts
```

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

The judge reads problems from the database. Their tests are stored under
`data/tests/<hash>/`. There are two ways to add one.

### From a folder (easiest)

```
problems/
└── my-problem/              # folder name = the problem's id (slug)
    ├── problem.json
    ├── statement.md         # optional: Markdown, $...$ for math
    └── tests/
        ├── 1.in   1.ans     # tests 1..sample_count are shown as samples
        ├── 2.in   2.ans
        └── ...
```

`problem.json`:

```json
{
  "title": "My Problem",
  "time_limit_ms": 2000,
  "memory_limit_mb": 256,
  "checker": "token",
  "sample_count": 1
}
```

```bash
python3 -m judge.manage import-problem ../problems/my-problem --public
```

Running it again updates the problem and its tests. Leave out `--public` to
keep it hidden while you prepare it; hidden problems are visible only to admins.

### Through the API (admin)

1. `PUT /problems/my-problem` with the JSON fields above, plus
   `statement_md` and `is_public`.
2. `POST /problems/my-problem/tests` with a zip of `1.in, 1.ans, 2.in, 2.ans, …`.
   The files can sit at the top of the zip or inside one folder.

Both steps work from http://localhost:8000/docs after **Authorize**.

### Rules

| `checker` | Accepts when |
| --- | --- |
| `token` (default) | Output tokens equal the answer's tokens. Spacing and line endings are ignored |
| `float` | Numbers match within 1e-6 absolute or relative error |

- Tests must be numbered 1..N with no gaps, and every test needs both `.in` and `.ans`.
- Tests run in order, and judging stops at the first failure.
- Uploading new tests never disturbs a judge in progress: each version of the
  tests gets its own folder (named by its content hash), and each submission
  records which version it was judged on.
- Zip limits: 50 MB upload, 256 MB unpacked.

Test a solution against a folder without the API:

```bash
python3 -m judge.cli run path/to/solution.cpp ../problems/my-problem --sandbox isolate-nocg
```

---

## 9. Configuration

Put settings in `worker/.env` (see `.env.example`). Real environment variables
override the file.

| Variable | Default | Meaning |
| --- | --- | --- |
| `OJ_SECRET_KEY` | insecure dev key, with a warning | Signs login tokens. **Set it** |
| `OJ_DATABASE_URL` | `postgresql+psycopg://oj:oj@localhost/oj` | PostgreSQL connection |
| `OJ_REDIS_URL` | `redis://localhost:6379/0` | Redis connection |
| `OJ_SANDBOX` | `isolate-nocg` | `isolate` (cgroups), `isolate-nocg`, or `local` |
| `OJ_DATA_DIR` | `oj/data` | Uploaded test data |
| `OJ_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Frontend origins allowed to call the API |
| `OJ_SUBMIT_COOLDOWN_S` | `5` | Seconds between submissions per user (admins exempt) |
| `OJ_TOKEN_TTL_HOURS` | `24` | How long a login lasts |

`local` runs code with **no isolation at all**. It exists only for running the
tests on machines without isolate. Never use it for code you didn't write.

### Admin commands

```bash
python3 -m judge.manage create-admin HANDLE EMAIL     # new admin account
python3 -m judge.manage set-role HANDLE admin         # promote an existing user (or: user)
python3 -m judge.manage import-problem FOLDER [--public]
```

### Changing the database schema

Edit the models in `judge/db.py`, then:

```bash
alembic revision --autogenerate -m "add contests table"   # writes migrations/versions/xxxx.py
alembic upgrade head                                       # applies it
```

Read the generated file before applying it: autogenerate can't detect
everything (e.g. column renames look like drop + add). Commit it with the
model change.

---

## 10. Project layout

```
oj/
├── README.md
├── data/                       # uploaded tests (git-ignored)
├── problems/
│   └── aplusb/                 # sample problem
│       ├── problem.json
│       ├── tests/              # 1.in/1.ans ... 4.in/4.ans
│       └── solutions/          # one solution per verdict: ac, wa, tle, mle, re, ole, ce
└── worker/
    ├── .env.example            # copy to .env
    ├── alembic.ini
    ├── migrations/             # database schema history (Alembic)
    ├── requirements.txt
    ├── submit.py               # command-line client (register, login, submit)
    ├── judge/
    │   ├── server.py           # FastAPI app        (uvicorn judge.server:app)
    │   ├── api/
    │   │   ├── auth.py         # register, login, me
    │   │   ├── problems.py     # problems + test upload
    │   │   ├── submissions.py  # submit, read verdicts
    │   │   ├── ws.py           # live updates (/ws)
    │   │   └── deps.py         # DB session, current user, admin check
    │   ├── worker.py           # judge worker       (python3 -m judge.worker)
    │   ├── manage.py           # admin commands     (python3 -m judge.manage)
    │   ├── db.py               # PostgreSQL models
    │   ├── security.py         # password hashing, JWT tokens
    │   ├── jobs.py             # Redis stream queue
    │   ├── events.py           # Redis pub/sub for live updates
    │   ├── testsets.py         # test storage + zip validation
    │   ├── problems.py         # reads problem folders (CLI, import)
    │   ├── config.py           # settings (.env + environment)
    │   ├── sandbox.py          # isolate wrapper (+ local dev mode)
    │   ├── runner.py           # compile once, run each test in a fresh box, verdicts
    │   ├── checkers.py         # output comparison
    │   ├── languages.py        # compile/run commands per language
    │   └── cli.py              # judge one file without the API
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
| `ModuleNotFoundError: No module named 'fastapi'` (or `jwt`, `alembic`, ...) | Activate the venv (`source .venv/bin/activate`), then `pip install -r requirements.txt` |
| `Connection refused` on port 5432 or 6379 | Databases not running. Start them ([step 4.1](#41-start-both-services)). On WSL this is needed after every restart |
| `password authentication failed for user "oj"` | Redo [step 4.2](#42-create-the-database-user-and-databases), or fix `OJ_DATABASE_URL` |
| `relation "users" does not exist` (or any table) | `alembic upgrade head` |
| `alembic upgrade head` fails with `relation "submissions" already exists` | Tables were made before migrations existed (early versions). On a dev machine, recreate the database: `sudo -u postgres psql -c "DROP DATABASE oj;" -c "CREATE DATABASE oj OWNER oj;"`, then `alembic upgrade head` |
| `UserWarning: OJ_SECRET_KEY is not set` | Do [step 5.1](#51-settings-file) |
| `not logged in` from `submit.py` | `python3 submit.py login HANDLE`. Tokens expire after 24 h |
| `HTTP 429: wait N s before submitting again` | Submit cooldown. Wait, or set `OJ_SUBMIT_COOLDOWN_S=0` in `.env` for development |
| `HTTP 409: this problem has no tests yet` | Upload tests, or re-run `import-problem` |
| `HTTP 404: unknown problem` but it exists | It's hidden. Make it public (`--public` or `is_public: true`), or use an admin account |
| Submission stays `QUEUED` forever | No worker running. Start `python3 -m judge.worker --box-id 0` |
| Verdict `IE`: "tests for ... are missing on this machine" | The worker can't see `OJ_DATA_DIR`. API and workers must use the same data folder |
| Browser console: *blocked by CORS policy* | Add the frontend's origin (e.g. `http://localhost:3000`) to `OJ_CORS_ORIGINS` and restart uvicorn |
| WebSocket rejected with HTTP 403 | Token missing or expired: log in again and pass `?token=` |
| WebSocket fails with *Unsupported upgrade request* | Uvicorn was installed without `[standard]`: `pip install -r requirements.txt` |
| `address already in use` on port 8000 | Another uvicorn is running. Stop it, or use `--port 8001` |
| `psql` shows `(END)` and seems stuck | It's a pager. Press `q`. Use `-P pager=off` to avoid it |
| `sudo: command not found` in PowerShell | Linux commands go in Ubuntu. Type `wsl` first |
| Every verdict is `IE` | Read the worker terminal. It logs the exact error |
| Memory shows ~17–70 MB for a tiny program | You're on `OJ_SANDBOX=local`, which counts the Python parent process. isolate reports real numbers |
| Times are noisy (a 1 ms program shows 5 ms) | Normal on laptops and WSL. Use a dedicated server and the `isolate-check-environment` tips for stable timing |
