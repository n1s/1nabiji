from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.voice.service import voice_service

router = APIRouter(prefix="/api/voice", tags=["voice"])


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    language: str = "ka"
    voice_id: str | None = None


@router.get("/health")
async def voice_health() -> dict[str, Any]:
    return voice_service.health()


@router.post("/stt")
async def voice_stt(
    file: UploadFile = File(...),
    language: str = Form("ka"),
    provider: str = Form("auto"),
) -> dict[str, Any]:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty audio upload")
    try:
        return await voice_service.transcribe(
            audio_bytes=raw,
            filename=file.filename or "voice.webm",
            content_type=file.content_type or "audio/webm",
            language=language,
            provider=provider,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Voice STT error: {exc}") from exc


@router.post("/tts")
async def voice_tts(req: TTSRequest) -> dict[str, Any]:
    try:
        return await voice_service.synthesize(
            text=req.text, language=req.language, voice_id=req.voice_id
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Voice TTS error: {exc}") from exc
