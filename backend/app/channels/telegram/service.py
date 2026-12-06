from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress

from aiogram import Bot, Dispatcher, Router
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)

from app.channels.telegram import bot as tg_bot

logger = logging.getLogger("1nabiji.telegram.runner")


def polling_enabled() -> bool:
    return os.getenv("TELEGRAM_POLLING", "").strip().lower() in {"1", "true", "yes", "on"}


def create_dispatcher() -> Dispatcher:
    dispatcher = Dispatcher()
    command_router = Router()

    @command_router.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        url = tg_bot.get_webapp_url()
        if not url.startswith("https://"):
            await message.answer(
                "⏳ The public HTTPS URL is still starting up. Try /start again in a few seconds."
            )
            return

        button = InlineKeyboardButton(
            text="👆 Confirm with biometrics",
            web_app=WebAppInfo(url=url),
        )
        await message.answer(
            "<b>1nabiji</b> — family approval\n\n"
            "Tap the button below to confirm with your fingerprint or face ID.\n"
            "This is used to approve orders above the automatic limit.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
        )

    dispatcher.include_router(command_router)
    return dispatcher


async def configure_menu_button(bot: Bot) -> None:
    url = tg_bot.get_webapp_url()
    if not url.startswith("https://"):
        return
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="Approvals", web_app=WebAppInfo(url=url))
        )
    except Exception as exc:
        logger.warning("Could not set chat menu button: %s", exc)


@asynccontextmanager
async def polling_lifespan(*, force: bool = False):
    """Run aiogram polling alongside the monolith, normally on one process."""
    if not force and not polling_enabled():
        yield
        return

    bot = tg_bot.get_bot()
    if bot is None:
        logger.warning("TELEGRAM_POLLING enabled but BOT_TOKEN is empty; polling disabled")
        yield
        return

    dispatcher = create_dispatcher()
    # A bot that cannot start is a Telegram problem, not an API problem: a
    # revoked token once crash-looped the whole monolith, taking the web app and
    # both Android clients with it. Log it, serve without the bot, say so.
    try:
        await configure_menu_button(bot)
    except Exception as exc:  # noqa: BLE001 - never fatal for the API
        logger.warning("Telegram polling not started (%s); the API runs without the bot", exc)
        if bot.session is not None:
            await bot.session.close()
        yield
        return

    task = asyncio.create_task(dispatcher.start_polling(bot, handle_signals=False))

    def _polling_died(finished: asyncio.Task[None]) -> None:
        """A poller that dies mid-flight stays dead quietly — unless we say so."""
        if finished.cancelled():
            return
        error = finished.exception()
        if error is not None:
            logger.warning("Telegram polling stopped with an error: %s", error)

    task.add_done_callback(_polling_died)
    logger.info("Telegram polling started in monolith process")
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await task
        if bot.session is not None:
            await bot.session.close()
        logger.info("Telegram polling stopped")
