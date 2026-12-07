# oj — Milestone 0: the judge runner

A command-line judge: give it a solution and a problem folder, and it compiles
the solution, runs every test in a sandbox, checks the output and prints a verdict.

```
$ python3 -m judge.cli run ../problems/aplusb/solutions/wa.cpp ../problems/aplusb --sandbox local
wa.cpp [cpp] on aplusb  (TL 1000 ms, ML 256 MB)
  test   1  WA                   2 ms     18.3 MB  token 1: expected '3', found '4'
verdict: WA  time 2 ms  memory 18.3 MB
```

(Local mode adds a ~18 MB memory baseline; isolate shows the program's real usage.)

## Layout

```
oj/
├── worker/
│   ├── judge/
│   │   ├── languages.py   # compile/run commands per language
│   │   ├── sandbox.py     # IsolateSandbox (prod) + LocalSandbox (dev only)
│   │   ├── checkers.py    # token and float comparison
│   │   ├── runner.py      # compile once, fresh box per test, verdict mapping
│   │   └── cli.py         # `python3 -m judge.cli run ...`
│   └── tests/test_judge.py
└── problems/aplusb/
    ├── problem.json       # time/memory limit, checker
    ├── tests/N.in, N.ans
    └── solutions/         # ac, wa, tle, mle, re, ole, ce — one per verdict
```

## Quick start (no isolate yet)

Needs Linux (or WSL2), Python 3.10+, g++ and `prlimit` (util-linux, usually preinstalled).

```bash
cd worker
pip install pytest && python3 -m pytest -q tests
python3 -m judge.cli run ../problems/aplusb/solutions/ac.cpp ../problems/aplusb --sandbox local
```

`--sandbox local` has **no isolation**. Use it only for your own test solutions.

## Install isolate (the real sandbox)

```bash
sudo apt install build-essential libcap-dev libsystemd-dev libseccomp-dev pkg-config
git clone https://github.com/ioi/isolate.git && cd isolate
make isolate && sudo make install

# isolate 2.x runs boxes under a sub-UID/GID range owned by user "isolate"
sudo useradd --system --no-create-home --shell /usr/sbin/nologin isolate
sudo usermod --add-subuids 200000-200999 --add-subgids 200000-200999 isolate

isolate --box-id=0 --init && isolate --box-id=0 --cleanup   # prints the box path
sudo isolate-check-environment     # tuning warnings; on WSL/dev machines most can be ignored
```

On a dev machine, `isolate-check-environment` warnings about SMT, address-space
randomisation and transparent hugepages only affect timing precision. Fix them
on the production judge server, not in WSL.

- `--sandbox isolate-nocg`: works right after install. Memory is limited by
  address space, and MLE is judged from peak RSS.
- `--sandbox isolate` (default): uses cgroups v2 for exact memory accounting.
  This is what production uses. It needs cgroup v2 (default on Ubuntu 22.04+)
  plus isolate's cgroup setup. Follow the cgroup section of isolate's README,
  which covers the `isolate-cg-keeper` service.

isolate is installed setuid, so no `sudo` is needed:

```bash
python3 -m judge.cli run ../problems/aplusb/solutions/ac.cpp ../problems/aplusb --sandbox isolate-nocg
```

## Check every verdict

```bash
for f in ac.cpp ac.py wa.cpp tle.cpp mle.cpp re.cpp re.py ole.cpp ce.cpp; do
  python3 -m judge.cli run ../problems/aplusb/solutions/$f ../problems/aplusb --sandbox isolate | tail -1
done
```

Expected: AC, AC, WA, TLE, MLE, RE, RE, OLE, CE.

## Adding a problem

```
problems/<slug>/problem.json   {"time_limit_ms": 2000, "memory_limit_mb": 256, "checker": "token"}
problems/<slug>/tests/1.in, 1.ans, 2.in, 2.ans, ...
```

`checker` is `token` (default, ignores whitespace) or `float` (1e-6 abs/rel error).

---

# Milestone 1: API + queue + workers

```
client ──POST /submissions──▶ FastAPI ──row──▶ PostgreSQL
                                 └──id──▶ Redis stream ──▶ worker(s) ──▶ isolate
client ◀──GET /submissions/{id}── FastAPI ◀── verdict saved by worker
```

The API never runs code. Workers pull ids from the Redis stream `judge:submissions`
(consumer group `workers`), judge them, save the verdict, then ACK. A job whose
worker died is reclaimed by another worker after 60 s of silence.

## One-time setup (Ubuntu / WSL)

```bash
sudo apt install -y postgresql redis-server python3-venv
sudo service postgresql start && sudo service redis-server start
sudo -u postgres psql -c "CREATE USER oj WITH PASSWORD 'oj';"
sudo -u postgres psql -c "CREATE DATABASE oj OWNER oj;"
sudo -u postgres psql -c "CREATE DATABASE oj_test OWNER oj;"

cd worker
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python3 -m judge.db          # creates the tables
python3 -m pytest -q tests   # 18 tests
```

After a WSL restart, start the services again:
`sudo service postgresql start && sudo service redis-server start`

## Run (three terminals, each: `cd ~/oj/worker && source .venv/bin/activate`)

```bash
uvicorn judge.server:app --port 8000       # 1: API
python3 -m judge.worker --box-id 0         # 2: worker (add more with --box-id 1, 2, ...)
python3 submit.py ../problems/aplusb/solutions/ac.cpp aplusb   # 3: client
```

Browser: http://localhost:8000/docs. Health and queue stats: http://localhost:8000/health

## Settings (environment variables)

| Variable | Default |
| --- | --- |
| `OJ_DATABASE_URL` | `postgresql+psycopg://oj:oj@localhost/oj` |
| `OJ_REDIS_URL` | `redis://localhost:6379/0` |
| `OJ_SANDBOX` | `isolate-nocg` (`isolate` with cgroups, `local` = no isolation) |
| `OJ_PROBLEMS_DIR` | `../problems` |
