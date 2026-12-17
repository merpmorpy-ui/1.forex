import os
from datetime import datetime, timedelta, timezone
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from sqlalchemy import Connection, text

from app.database import get_db

password_hash = PasswordHash.recommended()  # Argon2id
DUMMY_PASSWORD_HASH = password_hash.hash("invalid-login-check")
bearer = HTTPBearer(auto_error=False)
ACCESS_TOKEN_MINUTES = 30
ISSUER = "forex-ai"


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, stored_hash: str) -> bool:
    return password_hash.verify(password, stored_hash)


def _auth_secret() -> str:
    secret = os.getenv("AUTH_SECRET", "")
    if len(secret) < 32 or secret.startswith("replace-with-"):
        raise HTTPException(
            status_code=503,
            detail="Authentication is not configured. Set a random AUTH_SECRET in backend/.env.",
        )
    return secret


def create_access_token(user_id: int) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": str(user_id), "iat": int(now.timestamp()), "exp": now + timedelta(minutes=ACCESS_TOKEN_MINUTES), "iss": ISSUER},
        _auth_secret(),
        algorithm="HS256",
    )


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    connection: Annotated[Connection, Depends(get_db)],
) -> dict[str, object]:
    unauthorized = HTTPException(
        status_code=401,
        detail="Sign in to continue.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized

    try:
        claims = jwt.decode(
            credentials.credentials,
            _auth_secret(),
            algorithms=["HS256"],
            issuer=ISSUER,
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
        user_id = int(claims["sub"])
        issued_at = int(claims["iat"])
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise unauthorized from exc

    user = connection.execute(
        text(
            """SELECT user_id, username, role, is_active, password_changed_at
               FROM users WHERE user_id = :user_id"""
        ),
        {"user_id": user_id},
    ).mappings().one_or_none()
    if user is None or not user["is_active"]:
        raise unauthorized
    changed = user["password_changed_at"]
    if changed is not None and issued_at < int(changed.timestamp()):
        raise unauthorized  # the password changed after this token was issued, so the old sessions end
    result = dict(user)
    result.pop("password_changed_at", None)
    return result


def require_admin(
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
) -> dict[str, object]:
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator access is required.")
    return current_user


def require_data_editor(
    current_user: Annotated[dict[str, object], Depends(get_current_user)],
) -> dict[str, object]:
    if current_user["role"] not in {"admin", "researcher"}:
        raise HTTPException(status_code=403, detail="Researcher or administrator access is required to import data.")
    return current_user
