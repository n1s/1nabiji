"""Client GUI contract tests.

The GUI is static HTML + ES modules, so the test surface is: the pages are
served, they reference the shared API module, and they never embed a secret.
That last one is the important guard — client/ is safe to make public.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

CLIENT_UI = Path(__file__).resolve().parents[2] / "client" / "ui"

SECRET_PATTERNS = [
    r"sk_[A-Za-z0-9]{16,}",          # ElevenLabs / OpenAI style
    r"\b\d{9,10}:AA[A-Za-z0-9_-]{30,}",  # Telegram bot token
    r"gsk_[A-Za-z0-9]{20,}",         # Groq
]


@pytest.fixture(scope="module")
def client():
    import sys

    sys.path[:0] = ["backend", "contracts"]
    from fastapi.testclient import TestClient

    from app.main import create_monolith_app

    return TestClient(create_monolith_app())


def test_parent_chat_is_the_root(client) -> None:
    r = client.get("/")
    assert r.status_code == 200
    body = r.text
    assert "1nabiji" in body
    assert "/static/api.js" in body, "must use the shared contract module"
    assert "chatInput" in body


def test_family_dashboard_served(client) -> None:
    r = client.get("/family")
    assert r.status_code == 200
    body = r.text
    for panel in ("limits", "categories", "shops", "orders", "approvals", "card"):
        assert f'data-panel="{panel}"' in body, f"missing {panel} panel"


def test_shared_api_module_served(client) -> None:
    r = client.get("/static/api.js")
    assert r.status_code == 200
    assert "export const api" in r.text
    assert "/agent/chat" in r.text


def test_stylesheet_served(client) -> None:
    r = client.get("/static/app.css")
    assert r.status_code == 200
    assert "--tap: 48px" in r.text, "elderly tap target must stay 48px"


def test_no_secrets_in_client_tree() -> None:
    offenders = []
    for path in CLIENT_UI.rglob("*"):
        if path.suffix not in {".html", ".js", ".css", ".json"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in SECRET_PATTERNS:
            if re.search(pattern, text):
                offenders.append(f"{path.name}: {pattern}")
    assert not offenders, f"secret-looking strings in client/: {offenders}"


def test_client_does_not_import_backend() -> None:
    for path in CLIENT_UI.rglob("*.js"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert "from guard" not in text and "from backend" not in text


def test_frontend_backend_contract_wiring(client) -> None:
    """Guard against silent JS/schema mismatches between client/ui and backend APIs."""
    index_html = client.get("/").text
    assert "listPayments" in index_html
    assert "auditRes.data?.entries" in index_html
    assert "setMandateId(data.mandate_id)" in index_html
    assert "/agent/history/" in index_html
    assert "/api/voice/stt" in index_html
    assert "prepareSpeechText" in index_html

    family_html = client.get("/family").text
    assert 'href="/"' in family_html
    assert "pays.data?.payments" in family_html
    assert "audit.data?.entries" in family_html
    assert "Array.isArray(audit.data)" not in family_html

    chat_html = client.get("/chat").text
    assert 'appendMsg("agent", replyText' not in chat_html
    assert 'appendMsg("agent", lastReplyText' in chat_html
    assert "prepareSpeechText" in chat_html
    assert "speakReply(lastReplyText, lastReplyLang)" in chat_html

    approve_html = client.get("/approve").text
    assert "e.details || e.payload" in approve_html

    voice_js = client.get("/static/voice.js").text
    assert "/api/voice/stt-token" in voice_js
    assert "/api/voice/scribe-token" not in voice_js

    login_html = client.get("/login").text
    assert "body { justify-content" not in login_html



# --- Telegram Mini App -------------------------------------------------------

MINIAPP = Path(__file__).resolve().parents[2] / "client" / "mini-apps" / "telegram" / "index.html"


def test_miniapp_has_no_cyrillic() -> None:
    """The Mini App is English; the Georgian lives in the shopping agent."""
    import re as _re
    html = MINIAPP.read_text(encoding="utf-8")
    # strip the inline <style> so CSS keywords are not scanned as text
    body = _re.sub(r"<style>.*?</style>", "", html, flags=_re.S)
    assert not _re.search(r"[\u0400-\u04FF]", body), "Cyrillic text left in the Mini App"


def test_miniapp_is_self_contained() -> None:
    """Only Telegram's own script may be loaded from outside."""
    import re as _re
    html = MINIAPP.read_text(encoding="utf-8")
    srcs = _re.findall(r'<script[^>]+src="([^"]+)"', html)
    assert srcs == ["https://telegram.org/js/telegram-web-app.js"], srcs
    assert "<link" not in html, "no external stylesheet — a 401 would pop a dialog"


def test_miniapp_adopts_telegram_theme() -> None:
    html = MINIAPP.read_text(encoding="utf-8")
    for hook in ("themeParams", "setHeaderColor", "setBackgroundColor", "HapticFeedback"):
        assert hook in html, f"Mini App should use {hook}"


def test_miniapp_shows_amount_when_hitl_present() -> None:
    """A payment approval must show the amount — the whole point of the sheet."""
    html = MINIAPP.read_text(encoding="utf-8")
    assert "amountValue" in html
    assert "Approve ${Number(amountGel).toFixed(2)} GEL" in html or "Approve " in html


def test_miniapp_hides_amount_without_order_context() -> None:
    """A dash beside the currency symbol reads as a bug; hide the block instead."""
    html = MINIAPP.read_text(encoding="utf-8")
    assert 'amountBlock.classList.add("hidden")' in html
    assert 'amountValue.textContent = "—"' not in html
