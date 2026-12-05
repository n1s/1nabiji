from __future__ import annotations

import logging
from typing import Any

from openai import AsyncOpenAI

from agent.config import settings
from agent.models import TranscribeResponse

logger = logging.getLogger("1nabiji.agent.voice")


class GroqSpeechClient:
    """Speech-to-text adapter using Groq Whisper (whisper-large-v3) over OpenAI SDK."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else settings.openai_api_key).strip()
        self.base_url = (base_url if base_url is not None else settings.openai_base_url).strip()
        self.model = (model if model is not None else settings.stt_model).strip() or "whisper-large-v3"

    @property
    def has_valid_key(self) -> bool:
        if not self.api_key:
            return False
        low = self.api_key.lower()
        return not any(b in low for b in ("placeholder", "changeme", "your_key", "your-api-key"))

    def _build_client(self) -> AsyncOpenAI:
        kw: dict[str, Any] = {"api_key": self.api_key, "timeout": 20.0}
        if self.base_url:
            kw["base_url"] = self.base_url
        return AsyncOpenAI(**kw)

    async def transcribe(
        self,
        *,
        audio_bytes: bytes,
        filename: str = "voice.webm",
        content_type: str = "audio/webm",
        language: str = "ka",
    ) -> TranscribeResponse:
        if not self.has_valid_key:
            raise RuntimeError("OPENAI_API_KEY / Groq key is not configured for Whisper STT")

        lang_arg = None if language in ("", "auto") else language
        async with self._build_client() as client:
            kwargs: dict[str, Any] = {
                "model": self.model,
                "file": (filename, audio_bytes, content_type or "audio/webm"),
            }
            if lang_arg:
                kwargs["language"] = lang_arg
            if lang_arg in (None, "ka"):
                kwargs["prompt"] = (
                    "გამარჯობა, მე მინდა ვიყიდო პროდუქტები: პური, რძე, კვერცხი, ყველი, "
                    "შოკოლადი, კანფეტები, ყურძენი, ხინკალი, არაყი, ჭაჭა, წყალი, ყავა, ჩაი."
                )
            resp = await client.audio.transcriptions.create(**kwargs)
        text = str(getattr(resp, "text", "") or "").strip()
        return TranscribeResponse(
            text=text,
            language=lang_arg or "ka",
            model=self.model,
            used_stt=True,
        )
