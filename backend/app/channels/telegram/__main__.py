from __future__ import annotations

import asyncio
import os

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.channels.telegram import bot as tg_bot
from app.channels.telegram import service
from app.channels.telegram.router import router as tg_api_router


async def run_standalone() -> None:
    bot = tg_bot.get_bot()
    if bot is None:
        raise RuntimeError("BOT_TOKEN is not set in environment or .env")

    app = FastAPI(title="1nabiji Telegram Biometry Channel")
    app.include_router(tg_api_router)

    @app.get("/")
    async def root_webapp() -> FileResponse:
        return FileResponse(tg_bot.STATIC_INDEX)

    @app.post("/api/verify")
    async def legacy_verify(payload: tg_bot.VerifyBiometricRequest):
        return await tg_bot.handle_biometric_verify(payload)

    host = os.getenv("HOST", "0.0.0.0").strip()
    port = int(os.getenv("PORT", "8099"))
    server = uvicorn.Server(uvicorn.Config(app=app, host=host, port=port, log_level="info"))
    async with service.polling_lifespan(force=True):
        await server.serve()


if __name__ == "__main__":
    asyncio.run(run_standalone())
