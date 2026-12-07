"""Admin commands.

    python3 -m judge.manage create-admin HANDLE EMAIL      # asks for a password
    python3 -m judge.manage set-role HANDLE admin|user
    python3 -m judge.manage import-problem ../problems/aplusb [--public]
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from sqlalchemy import select

from .db import Problem, Session, User
from .problems import SLUG_RE, load_problem_folder
from .security import hash_password
from .testsets import store_folder


def create_admin(handle: str, email: str, password: str | None) -> None:
    password = password or getpass.getpass("password (min 8 chars): ")
    if len(password) < 8:
        sys.exit("password must be at least 8 characters")
    with Session() as s:
        if s.scalar(select(User).where((User.handle == handle) | (User.email == email.lower()))):
            sys.exit(f"a user with handle '{handle}' or email '{email}' already exists "
                     f"(use set-role to promote an existing user)")
        s.add(User(handle=handle, email=email.lower(), role="admin",
                   password_hash=hash_password(password)))
        s.commit()
    print(f"admin '{handle}' created")


def set_role(handle: str, role: str) -> None:
    with Session() as s:
        user = s.scalar(select(User).where(User.handle == handle))
        if user is None:
            sys.exit(f"no user '{handle}'")
        user.role = role
        s.commit()
    print(f"{handle} is now {role}")


def import_problem(folder: Path, public: bool) -> None:
    cfg = load_problem_folder(folder)
    if not SLUG_RE.match(cfg["slug"]):
        sys.exit(f"bad slug '{cfg['slug']}': use lowercase letters, digits, '-' and '_'")
    testset_hash, test_count = store_folder(cfg.pop("tests_dir"))
    with Session() as s:
        problem = s.scalar(select(Problem).where(Problem.slug == cfg["slug"]))
        created = problem is None
        if created:
            problem = Problem(slug=cfg["slug"])
            s.add(problem)
        for key, value in cfg.items():
            setattr(problem, key, value)
        problem.testset_hash, problem.test_count = testset_hash, test_count
        if public:
            problem.is_public = True
        s.commit()
        state = "public" if problem.is_public else "hidden (use --public, or set is_public via the API)"
    print(f"{'created' if created else 'updated'} '{cfg['slug']}': {test_count} tests, {state}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="judge.manage")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("create-admin")
    p.add_argument("handle")
    p.add_argument("email")
    p.add_argument("--password", help="skip the prompt (avoid on shared machines: it lands in shell history)")
    p = sub.add_parser("set-role")
    p.add_argument("handle")
    p.add_argument("role", choices=["admin", "user"])
    p = sub.add_parser("import-problem")
    p.add_argument("folder", type=Path)
    p.add_argument("--public", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "create-admin":
        create_admin(args.handle, args.email, args.password)
    elif args.cmd == "set-role":
        set_role(args.handle, args.role)
    else:
        import_problem(args.folder, args.public)


if __name__ == "__main__":
    main()
