import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
from pathlib import Path
from urllib.parse import parse_qsl

import uvicorn
from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
STATIC_INDEX = BASE_DIR / "static" / "index.html"

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
HOST = os.getenv("HOST", "0.0.0.0").strip()
PORT = int(os.getenv("PORT", "8000"))

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set in environment or .env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("ducktape-biometric")

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
router = Router()
dp = Dispatcher()
dp.include_router(router)
app = FastAPI(title="Telegram Fingerprint Mini App")

RUNTIME_WEBAPP_URL: str = ""
TUNNEL_URL_PATTERN = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


def get_webapp_url() -> str:
    return WEBAPP_URL or RUNTIME_WEBAPP_URL


def verify_telegram_init_data(init_data: str, bot_token: str) -> dict | None:
    """Validate Telegram Mini App initData via HMAC-SHA256."""
    if not init_data:
        return None

    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        return None

    data_check_string = "\n".join(
        f"{k}={v}" for k, v in sorted(parsed.items(), key=lambda item: item[0])
    )
    secret_key = hmac.new(
        b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
    ).digest()
    calculated_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        return None

    if "user" in parsed:
        try:
            parsed["user"] = json.loads(parsed["user"])
        except json.JSONDecodeError:
            return None

    return parsed


class VerifyRequest(BaseModel):
    initData: str = ""
    verified: bool
    biometricType: str = "unknown"
    detail: str = ""


@app.get("/")
async def serve_webapp() -> FileResponse:
    return FileResponse(STATIC_INDEX)


@app.get("/health")
async def healthcheck() -> dict[str, bool]:
    return {"ok": True}


@app.post("/api/verify")
async def verify_biometric(payload: VerifyRequest) -> dict[str, str | bool]:
    validated = verify_telegram_init_data(payload.initData, BOT_TOKEN)
    if payload.initData and validated is None:
        raise HTTPException(status_code=403, detail="Invalid Telegram initData signature")

    status = "confirmed" if payload.verified else "denied"
    user_id = None
    if validated and isinstance(validated.get("user"), dict):
        user_id = validated["user"].get("id")

    if user_id:
        if payload.verified:
            text = (
                "✅ <b>ПОДТВЕРЖДЁН</b>\n"
                f"Биометрия успешно подтверждена ({payload.biometricType})."
            )
        else:
            reason = payload.detail or "Биометрическая проверка не пройдена."
            text = f"❌ <b>НЕ ПОДТВЕРЖДЁН</b>\n{reason}"

        try:
            await bot.send_message(chat_id=user_id, text=text)
        except Exception as exc:
            logger.warning("Failed to notify user %s: %s", user_id, exc)

    return {"ok": True, "verified": payload.verified, "status": status}


async def cmd_start(message: Message) -> None:
    webapp_url = get_webapp_url()
    if webapp_url.startswith("https://"):
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="👆 Подтвердить биометрию",
                        web_app=WebAppInfo(url=webapp_url),
                    )
                ]
            ]
        )
        await message.answer(
            "Нажмите кнопку ниже, чтобы подтвердить биометрию по отпечатку пальца.",
            reply_markup=keyboard,
        )
    else:
        await message.answer(
            "⏳ Публичный HTTPS-туннель ещё запускается, попробуйте /start через пару секунд.",
        )


router.message.register(cmd_start, CommandStart())


def find_cloudflared() -> str | None:
    local_bin = BASE_DIR / "cloudflared.exe"
    if local_bin.exists():
        return str(local_bin)
    return shutil.which("cloudflared")


async def start_auto_tunnel() -> tuple[asyncio.subprocess.Process | None, asyncio.Task | None]:
    binary = find_cloudflared()
    if not binary:
        logger.warning("cloudflared not found; set WEBAPP_URL in .env manually.")
        return None, None

    logger.info("Starting automatic HTTPS tunnel via %s ...", binary)
    proc = await asyncio.create_subprocess_exec(
        binary,
        "tunnel",
        "--protocol",
        "http2",
        "--url",
        f"http://127.0.0.1:{PORT}",
        "--no-autoupdate",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    tunnel_ready = asyncio.Event()

    async def _drain_output() -> None:
        global RUNTIME_WEBAPP_URL
        assert proc.stdout is not None
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="ignore").strip()
            match = TUNNEL_URL_PATTERN.search(line)
            if match and not RUNTIME_WEBAPP_URL:
                RUNTIME_WEBAPP_URL = match.group(0)
                logger.info("Tunnel URL assigned: %s", RUNTIME_WEBAPP_URL)
            if "Registered tunnel connection" in line and RUNTIME_WEBAPP_URL:
                logger.info("Public HTTPS tunnel connected and ready: %s", RUNTIME_WEBAPP_URL)
                tunnel_ready.set()

    drain_task = asyncio.create_task(_drain_output())
    try:
        await asyncio.wait_for(tunnel_ready.wait(), timeout=25.0)
    except asyncio.TimeoutError:
        logger.warning("Timed out waiting for cloudflared tunnel connection.")

    return proc, drain_task


async def configure_bot_ui() -> None:
    me = await bot.get_me()
    logger.info("Telegram bot started: @%s (id=%s)", me.username, me.id)

    webapp_url = get_webapp_url()
    if webapp_url.startswith("https://"):
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Биометрия",
                    web_app=WebAppInfo(url=webapp_url),
                )
            )
            logger.info("Chat menu button configured for %s", webapp_url)
        except Exception as exc:
            logger.warning("Could not set chat menu button: %s", exc)
    else:
        logger.warning("WEBAPP_URL is not ready yet.")


async def main() -> None:
    tunnel_proc: asyncio.subprocess.Process | None = None
    drain_task: asyncio.Task | None = None

    config = uvicorn.Config(
        app=app,
        host=HOST,
        port=PORT,
        log_level="info",
    )
    server = uvicorn.Server(config)
    server_task = asyncio.create_task(server.serve())

    try:
        if not WEBAPP_URL.startswith("https://"):
            tunnel_proc, drain_task = await start_auto_tunnel()

        await configure_bot_ui()
        await asyncio.gather(
            server_task,
            dp.start_polling(bot, handle_signals=False),
        )
    finally:
        server.should_exit = True
        if not server_task.done():
            server_task.cancel()
        if tunnel_proc is not None and tunnel_proc.returncode is None:
            tunnel_proc.terminate()
            try:
                await asyncio.wait_for(tunnel_proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                tunnel_proc.kill()
        if drain_task is not None and not drain_task.done():
            drain_task.cancel()
        if bot.session is not None:
            await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
