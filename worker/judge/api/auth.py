"""Register, log in, who am I."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as OrmSession

from ..db import User
from ..security import create_token, hash_password, verify_password
from .deps import current_user, get_db

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterIn(BaseModel):
    handle: str = Field(pattern=r"^[A-Za-z0-9_]{3,24}$", examples=["tourist"])
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254,
                       examples=["me@example.com"])
    password: str = Field(min_length=8, max_length=128)


class UserOut(BaseModel):
    id: int
    handle: str
    role: str
    created_at: datetime
    model_config = {"from_attributes": True}


class MeOut(UserOut):
    email: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


@router.post("/register", status_code=201, response_model=MeOut)
def register(body: RegisterIn, db: OrmSession = Depends(get_db)):
    email = body.email.lower()
    taken = db.scalar(select(User).where(or_(func.lower(User.handle) == body.handle.lower(),
                                             User.email == email)))
    if taken:
        field = "handle" if taken.handle.lower() == body.handle.lower() else "email"
        raise HTTPException(status.HTTP_409_CONFLICT, f"{field} already registered")
    user = User(handle=body.handle, email=email, password_hash=hash_password(body.password))
    db.add(user)
    db.commit()
    return user


@router.post("/login", response_model=TokenOut)
def login(form: OAuth2PasswordRequestForm = Depends(), db: OrmSession = Depends(get_db)):
    """Form fields `username` (handle or email) and `password`.

    Returns a bearer token: send it as `Authorization: Bearer <token>`.
    """
    ident = form.username.strip()
    user = db.scalar(select(User).where(or_(func.lower(User.handle) == ident.lower(),
                                            User.email == ident.lower())))
    if user is None or not verify_password(form.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong handle/email or password")
    return TokenOut(access_token=create_token(user.id), user=UserOut.model_validate(user))


@router.get("/me", response_model=MeOut)
def me(user: User = Depends(current_user)):
    return user
