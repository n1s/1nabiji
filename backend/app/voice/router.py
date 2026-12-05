"""Voice API: /api/voice/* (STT, TTS stream/buffered, browser token, health).

Provider switchable per request (`provider` form/query, `tts_provider` in body)
or globally via env (`VOICE_STT_PROVIDER`, `VOICE_TTS_PROVIDER`); `auto` picks
the first configured provider. Both providers satisfy the same contract, so the
UI never knows which one answered.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.voice.providers import VoiceError
from app.voice.service import voice_service

router = APIRouter(prefix="/api/voice", tags=["voice"])


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    language: str = "ka"
    voice_id: str | None = None
    provider: str = "auto"  # auto | elevenlabs | none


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
    except VoiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - upstream failure
        raise HTTPException(status_code=502, detail=f"Voice STT error: {exc}") from exc


@router.post("/tts")
async def voice_tts(req: TTSRequest) -> dict[str, Any]:
    """Buffered TTS (base64). Browser Web Speech fallback when unconfigured."""
    try:
        return await voice_service.synthesize(
            text=req.text, language=req.language, voice_id=req.voice_id, provider=req.provider
        )
    except VoiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover
        raise HTTPException(status_code=502, detail=f"Voice TTS error: {exc}") from exc


@router.post("/tts/stream")
async def voice_tts_stream(req: TTSRequest) -> StreamingResponse:
    """True streaming TTS (audio/mpeg chunks) — our ElevenLabs driver.

    Returns 503 when no provider is configured so the UI can fall back to the
    browser's speech synthesis instead of failing the turn.
    """
    try:
        stream = await voice_service.tts_stream(
            text=req.text, language=req.language, provider=req.provider
        )
    except VoiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if stream is None:
        raise HTTPException(status_code=503, detail="no_tts_provider_configured")

    async def _body():
        try:
            async for chunk in stream:
                yield chunk
        except VoiceError:
            # Never break the turn mid-stream; the client keeps what it has.
            return

    return StreamingResponse(_body(), media_type="audio/mpeg")


@router.get("/stt-token")
async def voice_stt_token(provider: str = "auto") -> dict[str, Any]:
    """Single-use token for browser-side realtime STT (Scribe WebSocket)."""
    try:
        return await voice_service.mint_stt_token(provider)
    except VoiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
