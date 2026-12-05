from __future__ import annotations

import base64
import os
from typing import Any

import httpx

from agent.voice import GroqSpeechClient


class VoiceGatewayService:
    """Unified Georgian Voice Layer: Groq Whisper STT + ElevenLabs `eleven_v4` STT/TTS."""

    def __init__(self) -> None:
        self.whisper = GroqSpeechClient()
        self.elevenlabs_api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
        self.elevenlabs_voice_id = (
            os.getenv("ELEVENLABS_VOICE_ID", "").strip() or "21m00Tcm4TlvDq8ikWAM"
        )
        self.elevenlabs_model = os.getenv("ELEVENLABS_MODEL", "eleven_v4").strip() or "eleven_v4"

    @property
    def elevenlabs_configured(self) -> bool:
        k = self.elevenlabs_api_key.lower()
        return bool(k) and not any(b in k for b in ("placeholder", "changeme", "your_key"))

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "whisper_stt_configured": self.whisper.has_valid_key,
            "whisper_model": self.whisper.model,
            "elevenlabs_configured": self.elevenlabs_configured,
            "elevenlabs_model": self.elevenlabs_model,
            "supported_languages": ["ka", "ru", "en"],
        }

    async def transcribe(
        self,
        *,
        audio_bytes: bytes,
        filename: str = "voice.webm",
        content_type: str = "audio/webm",
        language: str = "ka",
        provider: str = "auto",
    ) -> dict[str, Any]:
        pref = (provider or "auto").lower()
        if pref in ("auto", "whisper") and self.whisper.has_valid_key:
            res = await self.whisper.transcribe(
                audio_bytes=audio_bytes,
                filename=filename,
                content_type=content_type,
                language=language,
            )
            return {
                "text": res.text,
                "language": res.language,
                "provider": "groq_whisper",
                "model": res.model,
                "used_stt": res.used_stt,
            }

        if pref in ("auto", "elevenlabs") and self.elevenlabs_configured:
            async with httpx.AsyncClient(timeout=25.0) as client:
                files = {"file": (filename, audio_bytes, content_type)}
                data = {"model_id": "scribe_v1", "language_code": language}
                resp = await client.post(
                    "https://api.elevenlabs.io/v1/speech-to-text",
                    headers={"xi-api-key": self.elevenlabs_api_key},
                    files=files,
                    data=data,
                )
                resp.raise_for_status()
                body = resp.json()
            return {
                "text": str(body.get("text") or "").strip(),
                "language": language,
                "provider": "elevenlabs",
                "model": "scribe_v1",
                "used_stt": True,
            }

        raise RuntimeError(
            "No STT provider configured (set OPENAI_API_KEY for Groq Whisper or ELEVENLABS_API_KEY)."
        )

    async def synthesize(
        self,
        *,
        text: str,
        language: str = "ka",
        voice_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.elevenlabs_configured:
            return {
                "ok": True,
                "provider": "browser_webspeech_fallback",
                "language": language,
                "lang_bcp47": "ka-GE" if language == "ka" else ("ru-RU" if language == "ru" else "en-US"),
                "text": text,
                "audio_base64": None,
                "mime_type": None,
            }

        vid = (voice_id or self.elevenlabs_voice_id).strip()
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{vid}",
                headers={
                    "xi-api-key": self.elevenlabs_api_key,
                    "Content-Type": "application/json",
                },
                json={
                    "text": text,
                    "model_id": self.elevenlabs_model,
                },
            )
            resp.raise_for_status()
            audio_b64 = base64.b64encode(resp.content).decode("ascii")

        return {
            "ok": True,
            "provider": "elevenlabs",
            "model": self.elevenlabs_model,
            "language": language,
            "text": text,
            "audio_base64": audio_b64,
            "mime_type": "audio/mpeg",
        }


voice_service = VoiceGatewayService()
