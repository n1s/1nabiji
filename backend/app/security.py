"""Access control for the public deployment (simple, no extra infrastructure).

Two things every public demo needs and neither belongs in business logic:

1. **Basic auth** — the demo host is public. One shared credential for the
   parent view and the family panel is enough for a hackathon; real auth
   (Telegram Login, passkeys) is roadmap, not demo.
2. **Rate limiting** — a token bucket per client IP. Stops a stranger (or a
   runaway script) from burning Groq/ElevenLabs credits, and stops brute-forcing
   the basic-auth password.

Both are opt-in via env so local development stays frictionless:

    ACCESS_GUARD=off                      hard off-switch (tests, local runs)
    BASIC_AUTH_USER / FRONT_PASS          unset => auth disabled
                                          (FRONT_PASS wins; BASIC_AUTH_PASS is a
                                          backwards-compatible fallback)

Two ways in, both password-only for humans:

  * **Cookie gate (default for browsers)** — /login shows a single password
    field, POST /unlock verifies it and sets a signed HttpOnly cookie. No
    JavaScript, no browser popup. This is what a visitor sees.
  * **HTTP Basic** — still accepted, so `curl -u user:pass` and tests work.
    The browser popup only appears if a request *asks* for basic auth, which
    we no longer do (we redirect to /login instead).
    RATE_LIMIT_PER_MIN                    default 60 requests/min/IP
    RATE_LIMIT_BURST                      default 20

Design notes:
- Constant-time credential comparison (secrets.compare_digest) — a naive `==`
  leaks length/prefix timing.
- The bucket is in-process and per-IP; one uvicorn worker means that is
  accurate. With multiple workers it becomes per-worker (acceptable: it is a
  cost guard, not a quota).
- Health and the Telegram webhook are exempt: Telegram must reach the bot, and
  a load balancer must reach /health.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import deque

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response

# Paths that must stay reachable without credentials or limits.
_EXEMPT_PREFIXES = (
    "/health",
    "/login",   # the password page itself must be reachable unauthenticated
    "/unlock",
    "/logout",
    "/static",  # CSS/JS only, no data: a 401 here makes browsers show their
                # native credential dialog on top of the login page
    "/api/channels/telegram",  # Telegram pushes biometric verifications here
    "/telegram/webhook",
    "/docs",
    "/openapi.json",
)


COOKIE_NAME = "1nabiji_access"
COOKIE_TTL_SEC = int(os.environ.get("ACCESS_COOKIE_TTL_SEC", str(7 * 24 * 3600)))


def _cookie_secret() -> bytes:
    """Signing key for the access cookie.

    Derived from the password so there is no extra secret to configure: knowing
    the password is already sufficient to log in, so it adds no new exposure.
    """
    base = (os.getenv("FRONT_PASS", "") or os.getenv("BASIC_AUTH_PASS", "")).encode()
    return hashlib.sha256(b"1nabiji-access|" + base).digest()


def make_access_cookie() -> str:
    """`<issued_at>.<hmac>` — stateless, tamper-evident, expiring."""
    issued = str(int(time.time()))
    sig = hmac.new(_cookie_secret(), issued.encode(), hashlib.sha256).hexdigest()
    return f"{issued}.{sig}"


def access_cookie_valid(value: str) -> bool:
    if not value or "." not in value:
        return False
    issued, _, sig = value.partition(".")
    expected = hmac.new(_cookie_secret(), issued.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        age = time.time() - int(issued)
    except ValueError:
        return False
    return 0 <= age <= COOKIE_TTL_SEC


def _is_exempt(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") or path.startswith(p) for p in _EXEMPT_PREFIXES)


class RateLimiter:
    """Sliding-window token bucket per client key."""

    def __init__(self, per_minute: int, burst: int) -> None:
        self.per_minute = max(1, per_minute)
        # `burst` is extra headroom above the steady rate, not a separate cap:
        # capacity = per_minute + burst. A call with burst=0 is a pure
        # per-minute limit.
        self.capacity = self.per_minute + max(0, burst)
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        window = 60.0
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and now - bucket[0] > window:
                bucket.popleft()
            if len(bucket) >= self.capacity:
                retry = int(window - (now - bucket[0])) + 1
                return False, max(1, retry)
            bucket.append(now)
            # Opportunistic cleanup so the dict cannot grow unbounded.
            if len(self._hits) > 4096:
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] > window]:
                    self._hits.pop(k, None)
            return True, 0


class AccessGuardMiddleware(BaseHTTPMiddleware):
    """Basic auth + per-IP rate limiting, both optional via env."""

    def __init__(self, app, *, user: str = "", password: str = "", per_minute: int = 60, burst: int = 20) -> None:
        super().__init__(app)
        self.user = user
        self.password = password
        self.auth_enabled = bool(user and password)
        self.limiter = RateLimiter(per_minute, burst)

    @staticmethod
    def _client_ip(request: Request) -> str:
        # Caddy sets X-Forwarded-For; first entry is the real client.
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def _basic_ok(self, request: Request) -> bool:
        """True when a valid HTTP Basic credential was supplied."""
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("basic "):
            return False
        try:
            raw = base64.b64decode(header.split(" ", 1)[1], validate=True).decode("utf-8", "replace")
            user, _, password = raw.partition(":")
        except (binascii.Error, ValueError):
            return False
        ok_user = secrets.compare_digest(user, self.user)
        ok_pass = secrets.compare_digest(password, self.password)
        return ok_user and ok_pass

    def _check_auth(self, request: Request) -> Response | None:
        """None = allowed. A Response = refuse (redirect for pages, 401 for API).

        Cookie first (the login form), then HTTP Basic (curl/tests). We never
        send a WWW-Authenticate challenge for navigations, because that is what
        makes the browser show its native popup.
        """
        if not self.auth_enabled:
            return None

        if access_cookie_valid(request.cookies.get(COOKIE_NAME, "")):
            return None
        if self._basic_ok(request):
            return None

        wants_html = "text/html" in request.headers.get("accept", "")
        is_navigation = request.method in ("GET", "HEAD") and wants_html
        if is_navigation:
            return RedirectResponse("/login", status_code=303)
        return PlainTextResponse(
            "Authentication required",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="1nabiji", charset="UTF-8"'},
        )

    async def dispatch(self, request: Request, call_next):  # noqa: ANN001
        if request.scope.get("internal_monolith_call") is True:
            return await call_next(request)

        path = request.url.path
        if _is_exempt(path):
            return await call_next(request)

        ip = self._client_ip(request)
        allowed, retry_after = self.limiter.allow(ip)
        if not allowed:
            return JSONResponse(
                {"detail": "Too many requests"},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )

        denied = self._check_auth(request)
        if denied is not None:
            return denied

        response = await call_next(request)
        # Cheap hardening for a public demo.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response


def install(
    app,
    *,
    user: str | None = None,
    password: str | None = None,
    per_minute: int | None = None,
    burst: int | None = None,
) -> None:
    """Wire the guard from env (or explicit args, for tests).

    Explicit `user`/`password` args always win, so the guard's own tests work
    even when ACCESS_GUARD=off is set globally (the test suite sets it: an
    operator .env would otherwise 401 every TestClient call).
    """
    if user is None and password is None:
        if os.getenv("ACCESS_GUARD", "").strip().lower() in ("off", "0", "false", "no"):
            return
    app.add_middleware(
        AccessGuardMiddleware,
        user=os.getenv("BASIC_AUTH_USER", "") if user is None else user,
        password=(
            os.getenv("FRONT_PASS", "") or os.getenv("BASIC_AUTH_PASS", "")
        ) if password is None else password,
        per_minute=int(os.getenv("RATE_LIMIT_PER_MIN", "60")) if per_minute is None else per_minute,
        burst=int(os.getenv("RATE_LIMIT_BURST", "20")) if burst is None else burst,
    )
