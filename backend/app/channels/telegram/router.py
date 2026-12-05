from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.channels.telegram.bot import (
    STATIC_INDEX,
    VerifyBiometricRequest,
    get_bot_token,
    get_webapp_url,
    handle_biometric_verify,
)

router = APIRouter(prefix="/api/channels/telegram", tags=["telegram"])


@router.get("/health")
async def telegram_health() -> dict[str, Any]:
    return {
        "ok": True,
        "bot_configured": bool(get_bot_token()),
        "webapp_url": get_webapp_url() or None,
    }


@router.get("/biometry", include_in_schema=False)
async def serve_biometry_webapp() -> FileResponse:
    return FileResponse(STATIC_INDEX)


@router.post("/verify")
async def verify_biometric(payload: VerifyBiometricRequest) -> dict[str, Any]:
    return await handle_biometric_verify(payload)
