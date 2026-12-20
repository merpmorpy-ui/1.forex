"""Sign-up, sign-in, password change and account deletion.

Privacy by design: an account is only a username and a password hash. No email, name or phone number is asked for.
Every sign-up gets the 'viewer' role. That role can use its OWN paper account, AI settings and backtests,
and cannot change anything shared (market data, AI rules, news events, other users).
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.database import get_db
from app.security import DUMMY_PASSWORD_HASH, create_access_token, get_current_user, hash_password, require_admin, verify_password
from app.web_security import RateLimiter, client_ip, flag, normalize_username, password_problems

logger = logging.getLogger("forex_ai.auth")
router = APIRouter(prefix="/api/auth", tags=["auth"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin"])

# Only FAILURES count towards the sign-in limits, so normal use is never slowed down.
login_by_pair = RateLimiter(5, 15 * 60)    # one address guessing one account

login_by_ip = RateLimiter(30, 15 * 60)     # one address guessing many accounts
signup_by_ip = RateLimiter(5, 60 * 60)     # every attempt counts
password_by_user = RateLimiter(5, 15 * 60)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=128)


class DeleteAccountRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class AdminPasswordReset(BaseModel):
    new_password: str = Field(min_length=12, max_length=128)


def _too_many(seconds: int) -> HTTPException:
    return HTTPException(status_code=429, detail=f"Too many attempts. Try again in {max(1, round(seconds / 60))} minute(s).",
                         headers={"Retry-After": str(seconds)})


def _session(user_id: int, username: str, role: str) -> dict[str, object]:
    return {"access_token": create_access_token(user_id), "token_type": "bearer", "username": username, "role": role}


@router.get("/config")
def auth_config() -> dict[str, object]:
    """Public: lets the sign-in screen show or hide the sign-up form."""
    return {"signup_enabled": flag("SIGNUP_ENABLED", True), "password_min_length": 12}


@router.post("/register", status_code=201)
def register(body: RegisterRequest, request: Request, connection: Annotated[Connection, Depends(get_db)]) -> dict[str, object]:
    if not flag("SIGNUP_ENABLED", True):
        raise HTTPException(status_code=403, detail="New accounts are not being accepted right now.")
    ip = client_ip(request)
    wait = signup_by_ip.retry_after(ip)
    if wait:
        raise _too_many(wait)
    signup_by_ip.record(ip)  # before any expensive work, so attempts cannot be used to burn CPU
    username = normalize_username(body.username)
    if not re.fullmatch(r"[a-z0-9_.-]{3,32}", username):
        raise HTTPException(status_code=422, detail="Use 3 to 32 letters, numbers, dots, dashes or underscores.")
    problems = password_problems(body.password, username)
    if problems:
        raise HTTPException(status_code=422, detail=" ".join(problems))
    connection.execute(text("SELECT pg_advisory_xact_lock(727401)"))  # one sign-up at a time until this transaction ends
    
    if int(connection.execute(text("SELECT COUNT(*) FROM users")).scalar_one()) >= int(os.getenv("MAX_USERS", "200")):
        raise HTTPException(status_code=403, detail="This workspace is full. Ask the administrator for an account.")
    try:
        user = connection.execute(
            text("""INSERT INTO users (username, password_hash, role) VALUES (:username, :password_hash, 'viewer')
                    RETURNING user_id, username, role"""),
            {"username": username, "password_hash": hash_password(body.password)},
        ).mappings().one()
        connection.commit()
    except IntegrityError as exc:
        connection.rollback()
        raise HTTPException(status_code=409, detail="That username is already taken.") from exc
    logger.info("account created (user_id=%s)", user["user_id"])
    return _session(int(user["user_id"]), user["username"], user["role"])


@router.post("/login")
def login(body: LoginRequest, request: Request, connection: Annotated[Connection, Depends(get_db)]) -> dict[str, object]:
    ip, username = client_ip(request), normalize_username(body.username)
    keys = ((login_by_pair, f"{ip}|{username}"), (login_by_ip, ip))
    wait = max(limiter.retry_after(key) for limiter, key in keys)
    if wait:
        raise _too_many(wait)
    user = connection.execute(
        text("""SELECT user_id, username, password_hash, role, is_active FROM users WHERE lower(username) = :username"""),
        {"username": username},
    ).mappings().one_or_none()
    # An unknown name still costs one hash check, so response time does not reveal which names exist.
    matches = verify_password(body.password, user["password_hash"] if user else DUMMY_PASSWORD_HASH)
    if user is None or not user["is_active"] or not matches:
        for limiter, key in keys:
            limiter.record(key)
        logger.warning("sign-in failed from %s", ip)  # never log the name or the password
        raise HTTPException(status_code=401, detail="Username or password is incorrect.")
    login_by_pair.reset(f"{ip}|{username}")
    return _session(int(user["user_id"]), user["username"], user["role"])


@router.post("/change-password")
def change_password(
    body: ChangePasswordRequest,
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    user_id, key = int(current_user["user_id"]), f"user:{current_user['user_id']}"
    wait = password_by_user.retry_after(key)
    if wait:
        raise _too_many(wait)
    stored = connection.execute(text("SELECT password_hash FROM users WHERE user_id = :id"), {"id": user_id}).scalar_one()
    if not verify_password(body.current_password, stored):
        password_by_user.record(key)
        raise HTTPException(status_code=403, detail="Your current password is not correct.")
    if body.new_password == body.current_password:
        raise HTTPException(status_code=422, detail="Choose a password you have not used just now.")
    problems = password_problems(body.new_password, str(current_user["username"]))
    if problems:
        raise HTTPException(status_code=422, detail=" ".join(problems))
    connection.execute(text("UPDATE users SET password_hash = :hash, password_changed_at = :now WHERE user_id = :id"),
                       {"hash": hash_password(body.new_password), "now": datetime.now(timezone.utc), "id": user_id})
    connection.commit()
    password_by_user.reset(key)
    return _session(user_id, str(current_user["username"]), str(current_user["role"]))  # other sessions end, this one continues


@router.delete("/me")
def delete_my_account(
    body: DeleteAccountRequest,
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, bool]:
    """Deletes the account and, through the database's cascade rules, its paper account, positions, decisions,
    deposits, backtests and settings. Anonymous learning totals that were already pooled stay."""
    user_id, key = int(current_user["user_id"]), f"user:{current_user['user_id']}"
    wait = password_by_user.retry_after(key)
    if wait:
        raise _too_many(wait)
    stored = connection.execute(text("SELECT password_hash FROM users WHERE user_id = :id"), {"id": user_id}).scalar_one()
    if not verify_password(body.password, stored):
        password_by_user.record(key)
        raise HTTPException(status_code=403, detail="That password is not correct.")
    if current_user["role"] == "admin":
        connection.execute(text("SELECT user_id FROM users WHERE role = 'admin' AND is_active = TRUE ORDER BY user_id FOR UPDATE")).all()  # a second admin request waits here and then sees the first one's result
        others = connection.execute(text("SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = TRUE AND user_id <> :id"), {"id": user_id}).scalar_one()
        if not int(others):
            raise HTTPException(status_code=409, detail="You are the only administrator. Make someone else an administrator first.")
    connection.execute(text("DELETE FROM users WHERE user_id = :id"), {"id": user_id})
    connection.commit()
    logger.info("account deleted (user_id=%s)", user_id)
    return {"deleted": True}


@admin_router.post("/users/{user_id}/password")
def admin_reset_password(
    user_id: int,
    body: AdminPasswordReset,
    _: Annotated[dict[str, object], Depends(require_admin)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, bool]:
    """For a user who forgot their password. There is no email, so an administrator sets a temporary one."""
    username = connection.execute(text("SELECT username FROM users WHERE user_id = :id"), {"id": user_id}).scalar_one_or_none()
    if username is None:
        raise HTTPException(status_code=404, detail="User not found.")
    problems = password_problems(body.new_password, str(username))
    if problems:
        raise HTTPException(status_code=422, detail=" ".join(problems))
    connection.execute(text("UPDATE users SET password_hash = :hash, password_changed_at = :now WHERE user_id = :id"),
                       {"hash": hash_password(body.new_password), "now": datetime.now(timezone.utc), "id": user_id})
    connection.commit()
    return {"ok": True}
