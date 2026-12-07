"""Shared FastAPI dependencies: DB session, Redis, current user."""
from __future__ import annotations

from typing import Iterator

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session as OrmSession

from .. import jobs
from ..db import Session, User
from ..security import decode_token

redis_client = jobs.connect()

# tokenUrl makes the "Authorize" button in /docs log in through /auth/login.
oauth2 = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)


def get_db() -> Iterator[OrmSession]:
    with Session() as s:
        yield s


def optional_user(token: str | None = Depends(oauth2),
                  db: OrmSession = Depends(get_db)) -> User | None:
    if not token:
        return None
    user_id = decode_token(token)
    return db.get(User, user_id) if user_id is not None else None


def current_user(user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not logged in or token expired",
                            headers={"WWW-Authenticate": "Bearer"})
    return user


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "admin only")
    return user
