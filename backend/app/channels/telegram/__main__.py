from __future__ import annotations

import asyncio
import logging
import os

import uvicorn
from aiogram import Dispatcher, Router
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)
from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.channels.telegram import bot as tg_bot
from app.channels.telegram.router import router as tg_api_router

logger = logging.getLogger("zaricart.telegram.runner")


async def _start_auto_tunnel(port: int):
    binary = tg_bot.find_cloudflared()
    if not binary:
        logger.warning("cloudflared not found; set WEBAPP_URL in .env manually.")
        return None, None

    proc = await asyncio.create_subprocess_exec(
        binary,
        "tunnel",
        "--protocol",
        "http2",
        "--url",
        f"http://127.0.0.1:{port}",
        "--no-autoupdate",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    tunnel_ready = asyncio.Event()

    async def _drain() -> None:
        assert proc.stdout is not None
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="ignore").strip()
            m = tg_bot.TUNNEL_URL_PATTERN.search(line)
            if m and not tg_bot.RUNTIME_WEBAPP_URL:
                tg_bot.RUNTIME_WEBAPP_URL = m.group(0)
                logger.info("Tunnel URL assigned: %s", tg_bot.RUNTIME_WEBAPP_URL)
            if "Registered tunnel connection" in line and tg_bot.RUNTIME_WEBAPP_URL:
                tunnel_ready.set()

    drain_task = asyncio.create_task(_drain())
    try:
        await asyncio.wait_for(tunnel_ready.wait(), timeout=25.0)
    except asyncio.TimeoutError:
        logger.warning("Timed out waiting for cloudflared tunnel connection.")
    return proc, drain_task


async def main() -> None:
    bot = tg_bot.get_bot()
    if bot is None:
        raise RuntimeError("BOT_TOKEN is not set in environment or .env")

    host = os.getenv("HOST", "0.0.0.0").strip()
    # The standalone bot serves the Mini App. When the monolith already owns
    # 8000 (normal on the server), run this on 8099 and let Caddy proxy the
    # Mini App route — PORT in the environment always wins.
    port = int(os.getenv("PORT", "8099"))

    app = FastAPI(title="1nabiji Telegram Biometry Channel")
    app.include_router(tg_api_router)

    @app.get("/")
    async def root_webapp() -> FileResponse:
        return FileResponse(tg_bot.STATIC_INDEX)

    @app.post("/api/verify")
    async def legacy_verify(payload: tg_bot.VerifyBiometricRequest):
        return await tg_bot.handle_biometric_verify(payload)

    # When WEBAPP_URL is already set (e.g. https://dev.heybatumi.com behind
    # Caddy), skip the cloudflared tunnel entirely — it only exists to give a
    # local port a public HTTPS origin.
    dp = Dispatcher()
    r = Router()

    @r.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        url = tg_bot.get_webapp_url()
        if url.startswith("https://"):
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="👆 Confirm with biometrics",
                            web_app=WebAppInfo(url=url),
                        )
                    ]
                ]
            )
            await message.answer(
                "<b>1nabiji</b> — family approval\n\n"
                "Tap the button below to confirm with your fingerprint or face ID.\n"
                "This is used to approve orders above the automatic limit.",
                reply_markup=kb,
            )
        else:
            await message.answer(
                "⏳ The public HTTPS URL is still starting up. Try /start again in a few seconds."
            )

    dp.include_router(r)

    server = uvicorn.Server(uvicorn.Config(app=app, host=host, port=port, log_level="info"))
    server_task = asyncio.create_task(server.serve())
    tunnel_proc = drain_task = None
    try:
        if not tg_bot.get_webapp_url().startswith("https://"):
            tunnel_proc, drain_task = await _start_auto_tunnel(port)
        url = tg_bot.get_webapp_url()
        if url.startswith("https://"):
            try:
                await bot.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(
                        text="Approvals", web_app=WebAppInfo(url=url)
                    )
                )
            except Exception as exc:
                logger.warning("Could not set chat menu button: %s", exc)
        await asyncio.gather(server_task, dp.start_polling(bot, handle_signals=False))
    finally:
        server.should_exit = True
        if not server_task.done():
            server_task.cancel()
        if tunnel_proc is not None and tunnel_proc.returncode is None:
            tunnel_proc.terminate()
        if drain_task is not None and not drain_task.done():
            drain_task.cancel()
        if bot.session is not None:
            await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
