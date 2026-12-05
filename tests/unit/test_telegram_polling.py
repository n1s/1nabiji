from __future__ import annotations

import asyncio
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "backend")]

from app.channels.telegram import bot as tg_bot
from app.channels.telegram import service


class _FakeBot:
    def __init__(self) -> None:
        self.session = _FakeSession()
        self.menu_url: str | None = None

    async def set_chat_menu_button(self, menu_button) -> None:
        self.menu_url = menu_button.web_app.url


class _FakeSession:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class _FakeDispatcher:
    def __init__(self) -> None:
        self.started = False
        self.cancelled = False

    async def start_polling(self, bot, *, handle_signals: bool) -> None:
        self.started = True
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            self.cancelled = True
            raise


def test_polling_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TELEGRAM_POLLING", raising=False)
    assert service.polling_enabled() is False


def test_lifespan_is_noop_when_polling_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.delenv("TELEGRAM_POLLING", raising=False)
        monkeypatch.setattr(tg_bot, "get_bot", lambda: pytest.fail("bot must not start"))
        async with service.polling_lifespan():
            assert True

    asyncio.run(scenario())


def test_lifespan_starts_and_stops_polling(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        bot = _FakeBot()
        dispatcher = _FakeDispatcher()
        monkeypatch.setenv("TELEGRAM_POLLING", "true")
        monkeypatch.setenv("WEBAPP_URL", "https://example.test/webapp")
        monkeypatch.setattr(tg_bot, "get_bot", lambda: bot)
        monkeypatch.setattr(service, "create_dispatcher", lambda: dispatcher)

        async with service.polling_lifespan():
            await asyncio.sleep(0)
            assert dispatcher.started is True
            assert bot.menu_url == "https://example.test/webapp"

        assert dispatcher.cancelled is True
        assert bot.session.closed is True

    asyncio.run(scenario())


def test_monolith_worker_does_not_start_polling_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import main as app_main

    monkeypatch.delenv("TELEGRAM_POLLING", raising=False)
    monkeypatch.setattr(tg_bot, "get_bot", lambda: pytest.fail("bot must not start"))
    with TestClient(app_main.create_monolith_app()):
        assert True
