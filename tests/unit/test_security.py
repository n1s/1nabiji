"""Access guard: basic auth + rate limiting (app/security.py).

These are the only things standing between a public demo host and someone
burning the Groq/ElevenLabs budget, so they get real tests, not a smoke check.
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "backend")]

from app.security import RateLimiter, install


def _basic(user: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def make_app(user: str = "", password: str = "", per_minute: int = 60) -> FastAPI:
    app = FastAPI()
    # burst=0 keeps the limit exactly per_minute, which is what these tests assert
    install(app, user=user, password=password, per_minute=per_minute, burst=0)

    @app.get("/")
    async def root() -> dict[str, str]:
        return {"ok": "yes"}

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"ok": "health"}

    @app.post("/api/channels/telegram/verify")
    async def verify() -> dict[str, str]:
        return {"ok": "tg"}

    return app


# --- basic auth --------------------------------------------------------------

def test_auth_disabled_when_unconfigured() -> None:
    c = TestClient(make_app())
    assert c.get("/").status_code == 200


def test_auth_requires_credentials() -> None:
    c = TestClient(make_app(user="family", password="s3cret"))
    r = c.get("/")
    assert r.status_code == 401
    assert "Basic" in r.headers["www-authenticate"]


def test_auth_accepts_correct_credentials() -> None:
    c = TestClient(make_app(user="family", password="s3cret"))
    assert c.get("/", headers=_basic("family", "s3cret")).status_code == 200


def test_auth_rejects_wrong_password_and_user() -> None:
    c = TestClient(make_app(user="family", password="s3cret"))
    assert c.get("/", headers=_basic("family", "wrong")).status_code == 401
    assert c.get("/", headers=_basic("intruder", "s3cret")).status_code == 401


def test_auth_rejects_garbage_header() -> None:
    c = TestClient(make_app(user="family", password="s3cret"))
    assert c.get("/", headers={"Authorization": "Basic !!!notbase64"}).status_code == 401


def test_health_and_telegram_are_exempt() -> None:
    c = TestClient(make_app(user="family", password="s3cret"))
    assert c.get("/health").status_code == 200
    assert c.post("/api/channels/telegram/verify").status_code == 200


# --- rate limiting -----------------------------------------------------------

def test_rate_limiter_allows_burst_then_blocks() -> None:
    rl = RateLimiter(per_minute=3, burst=0)
    results = [rl.allow("1.2.3.4")[0] for _ in range(5)]
    assert results == [True, True, True, False, False]


def test_rate_limiter_is_per_key() -> None:
    rl = RateLimiter(per_minute=1, burst=0)
    assert rl.allow("a")[0] is True
    assert rl.allow("a")[0] is False
    assert rl.allow("b")[0] is True, "a different IP must get its own bucket"


def test_rate_limit_returns_429_with_retry_after() -> None:
    app = make_app(per_minute=2)  # burst defaults to 20 in install()
    c = TestClient(app)
    codes = [c.get("/").status_code for _ in range(4)]
    assert 429 in codes
    r = c.get("/")
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1


def test_rate_limit_uses_forwarded_ip() -> None:
    app = make_app(per_minute=1)
    c = TestClient(app)
    assert c.get("/", headers={"X-Forwarded-For": "9.9.9.9"}).status_code == 200
    assert c.get("/", headers={"X-Forwarded-For": "9.9.9.9"}).status_code == 429
    assert c.get("/", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 200


# --- FRONT_PASS is the canonical password source -----------------------------

@pytest.fixture
def clean_env(monkeypatch):
    for k in ("BASIC_AUTH_USER", "FRONT_PASS", "BASIC_AUTH_PASS"):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def _env_app(monkeypatch, env: dict[str, str]):
    monkeypatch.setenv("ACCESS_GUARD", "on")  # override the suite-wide off-switch
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    app = FastAPI()
    install(app, per_minute=1000, burst=0)

    @app.get("/")
    async def root() -> dict[str, str]:
        return {"ok": "yes"}

    return TestClient(app)


def test_front_pass_is_used(clean_env) -> None:
    c = _env_app(clean_env, {"BASIC_AUTH_USER": "family", "FRONT_PASS": "frontpw"})
    assert c.get("/", headers=_basic("family", "frontpw")).status_code == 200
    assert c.get("/", headers=_basic("family", "nope")).status_code == 401


def test_basic_auth_pass_is_a_fallback(clean_env) -> None:
    c = _env_app(clean_env, {"BASIC_AUTH_USER": "family", "BASIC_AUTH_PASS": "legacy"})
    assert c.get("/", headers=_basic("family", "legacy")).status_code == 200


def test_front_pass_wins_over_basic_auth_pass(clean_env) -> None:
    c = _env_app(
        clean_env,
        {"BASIC_AUTH_USER": "family", "FRONT_PASS": "frontpw", "BASIC_AUTH_PASS": "legacy"},
    )
    assert c.get("/", headers=_basic("family", "frontpw")).status_code == 200
    assert c.get("/", headers=_basic("family", "legacy")).status_code == 401


def test_auth_disabled_without_password(clean_env) -> None:
    c = _env_app(clean_env, {"BASIC_AUTH_USER": "family"})
    assert c.get("/").status_code == 200


# --- cookie login (password page, no browser popup) --------------------------

def test_cookie_roundtrip_and_tamper() -> None:
    from app.security import access_cookie_valid, make_access_cookie

    token = make_access_cookie()
    assert access_cookie_valid(token) is True
    issued, _, sig = token.partition(".")
    assert access_cookie_valid(f"{issued}.{'0' * 64}") is False
    assert access_cookie_valid("garbage") is False
    assert access_cookie_valid("") is False


def test_login_page_has_no_username_field() -> None:
    """Password-only: exactly one input, and it is type=password."""
    from pathlib import Path

    html = (Path(__file__).resolve().parents[2] / "client" / "ui" / "login.html").read_text()
    import re as _re
    inputs = _re.findall(r"<input[^>]*>", html)
    pw_inputs = [i for i in inputs if 'type="password"' in i]
    assert len(pw_inputs) == 1, f"expected exactly one password input, got {pw_inputs}"
    assert 'name="user"' not in html and 'name="username"' not in html
    assert "<script" not in html.lower(), "login must work without JavaScript"
    assert 'action="/unlock"' in html


def test_navigation_redirects_to_login_instead_of_challenging() -> None:
    """A browser navigation must get 303 to /login, never a WWW-Authenticate
    header — that header is what triggers the native popup."""
    c = TestClient(make_app(user="family", password="s3cret"))
    r = c.get("/", headers={"Accept": "text/html"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"
    assert "www-authenticate" not in {k.lower() for k in r.headers}


def test_api_call_still_gets_401_challenge() -> None:
    c = TestClient(make_app(user="family", password="s3cret"))
    r = c.get("/", headers={"Accept": "application/json"})
    assert r.status_code == 401
    assert "Basic" in r.headers["www-authenticate"]


def test_static_is_exempt_so_login_never_pops_a_dialog() -> None:
    """A 401 on a stylesheet makes the browser show its credential dialog on top
    of the login page. Assets carry no data, so they stay open."""
    c = TestClient(make_app(user="family", password="s3cret"))
    r = c.get("/static/app.css")
    # No route in this minimal app, but crucially NOT a 401 challenge.
    assert r.status_code == 404
    assert "www-authenticate" not in {k.lower() for k in r.headers}


def test_login_page_references_no_authenticated_subresource() -> None:
    from pathlib import Path

    html = (Path(__file__).resolve().parents[2] / "client" / "ui" / "login.html").read_text()
    # Match real tags only — the page's own comment mentions <link> in prose.
    import re as _re
    assert 'href="/static' not in html
    assert not _re.search(r"<script\s+src=", html)
    assert not _re.search(r"<link\s+rel=", html)


def test_monolith_internal_calls_work_with_auth_enabled(clean_env) -> None:
    """When FRONT_PASS is set, authenticated /agent/chat must not 401 on internal
    ASGITransport hops (agent -> merchant / policy -> guard)."""
    clean_env.delenv("ACCESS_GUARD", raising=False)
    for k, v in {"BASIC_AUTH_USER": "family", "FRONT_PASS": "s3cret"}.items():
        clean_env.setenv(k, v)
    from app.main import create_monolith_app

    c = TestClient(create_monolith_app())
    # Unauthenticated API call is still rejected
    assert c.post("/agent/chat", json={"session_id": "sec_1", "message": "milk"}).status_code == 401
    # Authenticated call succeeds including internal agent -> merchant MCP/UCP calls
    r = c.post(
        "/agent/chat",
        headers=_basic("family", "s3cret"),
        json={"session_id": "sec_1", "message": "buy milk", "language": "en"},
    )
    assert r.status_code == 200, r.text
    assert r.json().get("basket") is not None

