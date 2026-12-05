"""Internal ASGI hops must authenticate when the access guard is on.

The monolith calls itself over httpx.ASGITransport (http://monolith.local),
which still executes the middleware stack. Without credentials those internal
calls 401 — which is exactly how this broke in production: the agent's MCP call
to the store was rejected by our own guard.
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "backend")]

from agent.clients import _internal_auth_headers as agent_headers
from app.payment.adapter import _internal_auth_headers as payment_headers
from app.policy.orchestrator import _internal_auth_headers as policy_headers
from guard.merchant_client import _internal_auth_headers as guard_headers
from payment.guard_client import _internal_auth_headers as payguard_headers

ALL = [agent_headers, payment_headers, policy_headers, guard_headers, payguard_headers]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for var in ("BASIC_AUTH_USER", "FRONT_PASS", "BASIC_AUTH_PASS"):
        monkeypatch.delenv(var, raising=False)


def test_no_credentials_means_no_header(monkeypatch) -> None:
    for fn in ALL:
        assert fn() == {}, f"{fn.__module__} must not invent credentials"


def test_header_built_from_front_pass(monkeypatch) -> None:
    monkeypatch.setenv("BASIC_AUTH_USER", "family")
    monkeypatch.setenv("FRONT_PASS", "pw123")
    expected = "Basic " + base64.b64encode(b"family:pw123").decode()
    for fn in ALL:
        assert fn()["Authorization"] == expected, fn.__module__


def test_basic_auth_pass_fallback(monkeypatch) -> None:
    monkeypatch.setenv("BASIC_AUTH_USER", "family")
    monkeypatch.setenv("BASIC_AUTH_PASS", "legacy")
    expected = "Basic " + base64.b64encode(b"family:legacy").decode()
    for fn in ALL:
        assert fn()["Authorization"] == expected


def test_front_pass_wins(monkeypatch) -> None:
    monkeypatch.setenv("BASIC_AUTH_USER", "family")
    monkeypatch.setenv("FRONT_PASS", "new")
    monkeypatch.setenv("BASIC_AUTH_PASS", "old")
    expected = "Basic " + base64.b64encode(b"family:new").decode()
    for fn in ALL:
        assert fn()["Authorization"] == expected
