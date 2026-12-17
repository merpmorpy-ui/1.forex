"""Checks the settings and repository for the mistakes that matter most before going online.

Run from backend/:   python -m app.security_selfcheck
Exit code 0 means every check passed, 1 means at least one FAIL. This checks YOUR setup. It is not a penetration test.
"""
from __future__ import annotations

import math
import os
import subprocess
from collections import Counter
from pathlib import Path

results: list[tuple[str, str, str]] = []


def check(level: str, name: str, detail: str = "") -> None:
    results.append((level, name, detail))
    print(f"  [{level}] {name}" + (f": {detail}" if detail else ""))


def entropy_bits(value: str) -> float:
    counts = Counter(value)
    return -sum(n / len(value) * math.log2(n / len(value)) for n in counts.values()) * len(value) if value else 0.0


def git(*args: str) -> str | None:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2], timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def main() -> int:
    production = os.getenv("PRODUCTION", "").lower() in ("1", "true", "yes")
    print(f"Mode: {'production' if production else 'development (set PRODUCTION=1 on the live server)'}\n")

    print("Secrets")
    secret = os.getenv("AUTH_SECRET", "")
    if len(secret) < 48 or secret.startswith("replace-with-"):
        check("FAIL", "AUTH_SECRET", "must be a random value of at least 48 characters")
    elif entropy_bits(secret) < 150:
        check("WARN", "AUTH_SECRET", "long enough but not very random. Generate one: python -c \"import secrets; print(secrets.token_urlsafe(48))\"")
    else:
        check("ok", "AUTH_SECRET is long and random")
    password = os.getenv("DB_PASSWORD", "")
    check("ok" if len(password) >= 16 and not password.startswith("replace-with") else "WARN", "DB_PASSWORD", "use 16 or more random characters" if len(password) < 16 else "")

    print("\nNetwork")
    origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
    if "*" in origins:
        check("FAIL", "CORS_ORIGINS", "a wildcard lets any website call the API")
    elif production and not origins:
        check("FAIL", "CORS_ORIGINS", "set it to your website address")
    elif production and any(not o.startswith("https://") for o in origins):
        check("FAIL", "CORS_ORIGINS", "production origins must start with https://")
    else:
        check("ok", "CORS_ORIGINS", ", ".join(origins) or "defaults to local development addresses")
    host = os.getenv("DB_HOST", "127.0.0.1")
    local = host in ("127.0.0.1", "localhost", "::1")
    check("ok" if local or os.getenv("DB_SSLMODE", "").lower() in ("require", "verify-full", "verify-ca") else "FAIL",
          "database connection is encrypted", "local database" if local else f"DB_SSLMODE={os.getenv('DB_SSLMODE', '') or 'not set'}")
    if production:
        check("ok" if os.getenv("TRUST_PROXY", "").lower() in ("1", "true", "yes") else "WARN", "TRUST_PROXY",
              "needed behind Render so the real visitor address is used for rate limits")

    print("\nSign-up")
    check("ok" if os.getenv("SIGNUP_ENABLED", "1").lower() in ("1", "true", "yes", "0", "false", "no") else "WARN", "SIGNUP_ENABLED",
          "on" if os.getenv("SIGNUP_ENABLED", "1").lower() in ("1", "true", "yes") else "off (nobody can register)")
    check("ok" if 1 <= int(os.getenv("MAX_USERS", "200")) <= 5000 else "WARN", "MAX_USERS", f"{os.getenv('MAX_USERS', '200')} accounts at most")

    print("\nRepository")
    tracked = git("ls-files", "backend/.env")
    if tracked is None:
        check("WARN", "git not available", "check by hand that backend/.env is not committed")
    else:
        check("FAIL" if tracked.strip() else "ok", "backend/.env is not tracked by git")
        history = git("log", "--all", "--oneline", "--", "backend/.env") or ""
        check("FAIL" if history.strip() else "ok", "backend/.env was never committed",
              "treat every secret in it as leaked and replace it" if history.strip() else "")
        ignored = subprocess.run(["git", "check-ignore", "backend/.env"], capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2]).stdout.strip()
        check("ok" if ignored else "FAIL", ".gitignore covers backend/.env")

    print("\nAccounts")
    try:
        from sqlalchemy import text
        from app.database import get_engine

        with get_engine().connect() as connection:
            admins = int(connection.execute(text("SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = TRUE")).scalar_one())
            check("ok" if admins >= 1 else "FAIL", "at least one active administrator", f"{admins} found")
            unprotected = connection.execute(text("SELECT COUNT(*) FROM users WHERE password_changed_at IS NULL AND role <> 'viewer'")).scalar_one()
            check("ok", "staff accounts", f"{int(unprotected)} have never changed their password. Ask them to use Settings > Your account")
    except Exception as exc:  # the database may simply be unreachable from here
        check("WARN", "could not read the accounts", exc.__class__.__name__)

    print("\nStill to run by hand (needs internet):  pip-audit   |   bandit -r app   |   npm audit --omit=dev   (in frontend)")
    fails = sum(1 for level, _, _ in results if level == "FAIL")
    print(f"\n{fails} failed, {sum(1 for l, _, _ in results if l == 'WARN')} warnings, {sum(1 for l, _, _ in results if l == 'ok')} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
