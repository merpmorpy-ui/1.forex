"""Web hardening shared by the whole API: rate limits, password rules, safe headers.

Everything here is in memory, so limits are per server process. That is right for one free web service.
If you ever run several copies, move the counters to a shared store such as Redis.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

MAX_BODY_BYTES = 6_000_000  # the CSV import allows 5 MB, plus headroom for the request envelope


def production() -> bool:
    return os.getenv("PRODUCTION", "").strip().lower() in ("1", "true", "yes")


def flag(name: str, default: bool) -> bool:
    value = os.getenv(name, "").strip().lower()
    return default if not value else value in ("1", "true", "yes")


class RateLimiter:
    """Sliding window: at most `limit` events per `window` seconds for each key."""

    def __init__(self, limit: int, window: float) -> None:
        self.limit, self.window = limit, window
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, key: str, now: float) -> deque[float]:
        events = self._events[key]
        while events and now - events[0] > self.window:
            events.popleft()
        return events

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Seconds until the key is allowed again, or 0 when it is not blocked."""
        now = time.monotonic() if now is None else now
        with self._lock:
            events = self._trim(key, now)
            if len(events) < self.limit:
                return 0
            return max(1, int(self.window - (now - events[0])) + 1)

    def record(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._trim(key, now).append(now)
            if len(self._events) > 50_000:  # never let the table grow without bound
                for stale in [k for k, v in self._events.items() if not v or now - v[-1] > self.window][:25_000]:
                    self._events.pop(stale, None)

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)


def client_ip(request: Request) -> str:
    """The caller's address. Behind one trusted proxy (TRUST_PROXY=1) the proxy appends the real address
    to X-Forwarded-For, so the LAST entry is the one the client cannot forge."""
    if flag("TRUST_PROXY", False):
        forwarded = request.headers.get("x-forwarded-for", "")
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if parts:
            return parts[-1][:64]
    return (request.client.host if request.client else "unknown")[:64]


def normalize_username(username: str) -> str:
    return username.strip().lower()


_COMMON = {
    "password", "password1", "password12", "password123", "password1234", "passw0rd1234", "letmein12345",
    "qwertyuiop12", "qwertyuiop123", "qwerty123456", "1qaz2wsx3edc", "iloveyou1234", "welcome12345",
    "administrator", "admin1234567", "123456789012", "1234567890123", "abcdefghijkl", "abc123456789",
    "changeme1234", "forexforex12", "forex-ai-1234", "trading12345", "monkey123456", "dragon123456",
}


def password_problems(password: str, username: str = "") -> list[str]:
    """Reasons a password is not acceptable. Length matters more than symbols, so passphrases are welcome."""
    problems = []
    if len(password) < 12:
        problems.append("Use at least 12 characters.")
    if len(password) > 128:
        problems.append("Use at most 128 characters.")
    lowered = password.lower()
    if lowered in _COMMON or lowered.rstrip("0123456789!") in _COMMON:
        problems.append("That password is too common.")
    if len(username) >= 3 and username.lower() in lowered:
        problems.append("The password must not contain your username.")
    if len(set(password)) < 5:
        problems.append("Use more different characters.")
    classes = sum(bool(re.search(pattern, password)) for pattern in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if classes < 2 and len(password) < 20:
        problems.append("Mix letters with numbers or symbols, or use a passphrase of 20 or more characters.")
    return problems


def api_docs_settings() -> dict[str, Any]:
    """The interactive API docs list every endpoint, so they are off in production."""
    return {"docs_url": None, "redoc_url": None, "openapi_url": None} if production() else {}


def install(app: FastAPI) -> None:
    """Adds safe headers, a request size cap and a general per-address request limit."""
    general = RateLimiter(int(os.getenv("API_RATE_PER_MINUTE", "300")), 60)

    @app.middleware("http")
    async def harden(request: Request, call_next):  # type: ignore[no-untyped-def]
        path = request.url.path
        declared = request.headers.get("content-length", "")

        if "chunked" in request.headers.get("transfer-encoding", "").lower():
            return JSONResponse({"detail": "Send the request with a Content-Length."}, status_code=411)
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "The request is too large."}, status_code=413)
        if path.startswith("/api/") and path != "/api/health":
            key = client_ip(request)
            wait = general.retry_after(key)
            if wait:
                return JSONResponse({"detail": "Too many requests. Please slow down."}, status_code=429, headers={"Retry-After": str(wait)})
            general.record(key)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"  # personal data must never sit in a shared cache
        if production():
            response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response
