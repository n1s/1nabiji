"""Voice providers — pluggable STT/TTS behind one interface.

Why this exists: the dev branch ships a Groq Whisper + ElevenLabs gateway
(`app/voice/service.py`). We want to keep *our* ElevenLabs driver — token
minting for browser STT (`scribe_v3_live` WebSocket) and true HTTP streaming
TTS — and be able to switch between providers per request or per env, so both
can be tested against the same contract.

Selection order (`VOICE_STT_PROVIDER` / `VOICE_TTS_PROVIDER`):
    auto   → first configured provider, in the order below
    groq   → Groq Whisper (STT only; no TTS)
    eleven → ElevenLabs (STT batch + browser token, TTS stream + batch)
    none   → never used explicitly; absence of config yields browser fallback

Provider list is ordered by preference; `auto` picks the first that is
configured, so a machine with only ELEVENLABS_API_KEY still works, and a
machine with both uses Groq for STT (cheaper) and ElevenLabs for TTS (Georgian
needs eleven_v4 family).

Contract (both providers implement):
    stt_transcribe(audio, filename, content_type, language) -> {text, provider, model}
    tts_stream(text, language) -> AsyncIterator[bytes]   (mp3)
    tts_synthesize(text, language) -> bytes              (buffered convenience)
    mint_stt_token() -> {token, expires_at}              (browser streaming)
    health() -> dict
"""

from __future__ import annotations

import base64
import logging
import os
import re
from collections.abc import AsyncIterator
from typing import Any, Protocol, runtime_checkable

import httpx

try:
    import edge_tts  # type: ignore[import-untyped]
except Exception:  # pragma: no cover - optional if uninstalled
    edge_tts = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# Georgian is only spoken by the v4/v3 model families (verified against the live
# models list, 2026-12-04). Anything else silently produces non-Georgian audio.
GEORGIAN_TTS_MODELS = frozenset(
    {"eleven_v4", "eleven_v4_turbo", "eleven_v3", "eleven_v3_conversational"}
)
DEFAULT_TTS_MODEL = "eleven_v4_turbo"
DEFAULT_VOICE_ID = "EXAVITQu4vr4xnSDxMaL"  # Sarah (premade; library is API-blocked on free tier)
DEFAULT_STT_MODEL = "scribe_v3_live"
DEFAULT_GROQ_STT_MODEL = "whisper-large-v3"
DEFAULT_KA_STT_PROMPT = (
    "გამარჯობა, მე მინდა ვიყიდო პროდუქტები: პური, რძე, კვერცხი, ყველი, "
    "შოკოლადი, კანფეტები, ყურძენი, ხინკალი, არაყი, ჭაჭა, წყალი, ყავა, ჩაი."
)

_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)

_EMOJI_AND_SYMBOLS_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\u2600-\u27BF"
    "\u2190-\u21FF"
    "\uFE0E\uFE0F\u200B-\u200D\uFEFF"
    "]+"
)

_EDGE_VOICES = {
    "ka": "ka-GE-EkaNeural",
    "ru": "ru-RU-SvetlanaNeural",
    "en": "en-US-JennyNeural",
}


def prepare_speech_text(text: str, language: str = "ka") -> str:
    """Normalize text for TTS: replace ₾ currency symbol and strip emojis/markdown
    so voices never read 'checkmark' or skip words around pictographs."""
    raw = str(text or "")
    gel_word = {"ka": " ლარი", "ru": " лари", "en": " GEL"}.get(language, " GEL")
    cleaned = raw.replace("₾", gel_word)
    cleaned = _EMOJI_AND_SYMBOLS_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("**", " ").replace("__", " ").replace("`", "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or raw.strip()


class VoiceError(RuntimeError):
    """Upstream voice failure. Routers translate this to a plain HTTP error."""


@runtime_checkable
class VoiceProvider(Protocol):
    name: str

    @property
    def configured(self) -> bool: ...

    def health(self) -> dict[str, Any]: ...

    async def stt_transcribe(
        self, *, audio: bytes, filename: str, content_type: str, language: str
    ) -> dict[str, Any]: ...

    async def tts_stream(self, *, text: str, language: str) -> AsyncIterator[bytes]: ...

    async def mint_stt_token(self) -> dict[str, Any]: ...


# --------------------------------------------------------------------------- #
# ElevenLabs
# --------------------------------------------------------------------------- #
class ElevenLabsProvider:
    """Our driver: single-use browser STT tokens + streamed Georgian TTS."""

    name = "elevenlabs"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        voice_id: str | None = None,
        model: str | None = None,
        stt_model: str | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.getenv("ELEVENLABS_API_KEY", "")).strip()
        self.voice_id = (
            voice_id if voice_id is not None else os.getenv("ELEVENLABS_VOICE_ID", "")
        ).strip() or DEFAULT_VOICE_ID
        self.model = (
            model if model is not None else os.getenv("ELEVENLABS_MODEL", "")
        ).strip() or DEFAULT_TTS_MODEL
        self.stt_model = (
            stt_model if stt_model is not None else os.getenv("ELEVENLABS_STT_MODEL", "")
        ).strip() or DEFAULT_STT_MODEL

    @property
    def configured(self) -> bool:
        key = self.api_key.lower()
        if not key or any(b in key for b in ("placeholder", "changeme", "your_key", "sk_...")):
            return False
        return True

    @property
    def georgian_capable(self) -> bool:
        return self.model in GEORGIAN_TTS_MODELS

    def health(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "configured": self.configured,
            "tts_model": self.model,
            "georgian_capable": self.georgian_capable,
            "stt_model": self.stt_model,
            "voice_id": self.voice_id,
        }

    @property
    def _headers(self) -> dict[str, str]:
        return {"xi-api-key": self.api_key}

    async def mint_stt_token(self) -> dict[str, Any]:
        """15-minute single-use token so the browser can open Scribe directly."""
        if not self.configured:
            raise VoiceError("elevenlabs_not_configured")
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(
                "https://api.elevenlabs.io/v1/single-use-token/realtime_scribe",
                headers=self._headers,
            )
            if resp.status_code != 200:
                raise VoiceError(f"token mint failed: HTTP {resp.status_code}")
            data = resp.json()
        return {"token": data.get("token"), "expires_at": data.get("expires_at"), "provider": self.name}

    async def stt_transcribe(
        self, *, audio: bytes, filename: str, content_type: str, language: str
    ) -> dict[str, Any]:
        """Batch STT (Scribe). Browser uses mint_stt_token + WebSocket instead."""
        if not self.configured:
            raise VoiceError("elevenlabs_not_configured")
        # Batch model id differs from the realtime one.
        batch_model = os.getenv("ELEVENLABS_STT_BATCH_MODEL", "scribe_v1").strip() or "scribe_v1"
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(
                "https://api.elevenlabs.io/v1/speech-to-text",
                headers=self._headers,
                files={"file": (filename, audio, content_type)},
                data={"model_id": batch_model, "language_code": language},
            )
            if resp.status_code != 200:
                raise VoiceError(f"stt failed: HTTP {resp.status_code}")
            body = resp.json()
        return {
            "text": str(body.get("text") or "").strip(),
            "language": language,
            "provider": self.name,
            "model": batch_model,
        }

    async def tts_stream(self, *, text: str, language: str) -> AsyncIterator[bytes]:
        if not self.configured:
            raise VoiceError("elevenlabs_not_configured")
        if language == "ka" and not self.georgian_capable:
            raise VoiceError(
                f"ELEVENLABS_MODEL={self.model!r} cannot speak Georgian; "
                f"use one of {sorted(GEORGIAN_TTS_MODELS)}"
            )
        spoken = prepare_speech_text(text, language)
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            async with client.stream(
                "POST",
                f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}/stream",
                headers={**self._headers, "Accept": "audio/mpeg"},
                json={"text": spoken, "model_id": self.model},
            ) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", "replace")[:200]
                    raise VoiceError(f"tts failed: HTTP {resp.status_code}: {body}")
                async for chunk in resp.aiter_bytes():
                    if chunk:
                        yield chunk

    async def tts_synthesize(self, *, text: str, language: str) -> bytes:
        return b"".join([c async for c in self.tts_stream(text=text, language=language)])

    async def tts_base64(self, *, text: str, language: str) -> dict[str, Any]:
        audio = await self.tts_synthesize(text=text, language=language)
        return {
            "audio_base64": base64.b64encode(audio).decode("ascii"),
            "mime_type": "audio/mpeg",
            "provider": self.name,
            "model": self.model,
            "language": language,
        }


# --------------------------------------------------------------------------- #
# Edge Neural TTS (keyless Georgian/Russian/English fallback)
# --------------------------------------------------------------------------- #
class EdgeTTSProvider:
    """Microsoft Edge Neural TTS fallback (ka-GE-EkaNeural, zero API key needed)."""

    name = "edge_tts"

    def voice_for(self, language: str) -> str:
        env_key = f"EDGE_TTS_VOICE_{(language or 'ka').upper()}"
        return os.getenv(env_key, "").strip() or _EDGE_VOICES.get(language, _EDGE_VOICES["ka"])

    @property
    def configured(self) -> bool:
        return edge_tts is not None

    @property
    def georgian_capable(self) -> bool:
        return True

    def health(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "configured": self.configured,
            "tts_model": self.voice_for("ka"),
            "georgian_capable": self.georgian_capable,
        }

    async def tts_stream(self, *, text: str, language: str) -> AsyncIterator[bytes]:
        if edge_tts is None:
            raise VoiceError("edge_tts_not_installed")
        spoken = prepare_speech_text(text, language)
        if not spoken:
            raise VoiceError("edge_tts_empty_text")
        voice = self.voice_for(language)
        try:
            comm = edge_tts.Communicate(spoken, voice, connect_timeout=6, receive_timeout=15)
            emitted = False
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    data = chunk.get("data") or b""
                    if data:
                        emitted = True
                        yield data
            if not emitted:
                raise VoiceError("edge_tts_empty_audio")
        except VoiceError:
            raise
        except Exception as exc:
            raise VoiceError(f"edge_tts failed: {exc}") from exc

    async def tts_synthesize(self, *, text: str, language: str) -> bytes:
        return b"".join([c async for c in self.tts_stream(text=text, language=language)])

    async def tts_base64(self, *, text: str, language: str) -> dict[str, Any]:
        audio = await self.tts_synthesize(text=text, language=language)
        return {
            "audio_base64": base64.b64encode(audio).decode("ascii"),
            "mime_type": "audio/mpeg",
            "provider": self.name,
            "model": self.voice_for(language),
            "language": language,
        }


# --------------------------------------------------------------------------- #
# Groq Whisper (STT only)
# --------------------------------------------------------------------------- #
class GroqWhisperProvider:
    """Dev branch's STT (OpenAI-compatible Groq endpoint). No TTS."""

    name = "groq_whisper"

    def __init__(self) -> None:
        self.api_key = os.getenv("OPENAI_API_KEY", "").strip()
        self.base_url = os.getenv("OPENAI_BASE_URL", "https://api.groq.com/openai/v1").strip()
        self.model = os.getenv("AGENT_STT_MODEL", DEFAULT_GROQ_STT_MODEL).strip() or DEFAULT_GROQ_STT_MODEL

    @property
    def configured(self) -> bool:
        key = self.api_key.lower()
        return bool(key) and not any(b in key for b in ("placeholder", "changeme", "your_key"))

    def health(self) -> dict[str, Any]:
        return {"provider": self.name, "configured": self.configured, "stt_model": self.model}

    async def stt_transcribe(
        self, *, audio: bytes, filename: str, content_type: str, language: str
    ) -> dict[str, Any]:
        if not self.configured:
            raise VoiceError("groq_not_configured")
        form_data: dict[str, str] = {"model": self.model}
        if language and language != "auto":
            form_data["language"] = language
        if language in ("ka", "auto", ""):
            prompt = os.getenv("AGENT_STT_PROMPT", DEFAULT_KA_STT_PROMPT).strip()
            if prompt:
                form_data["prompt"] = prompt
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(
                f"{self.base_url}/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                files={"file": (filename, audio, content_type)},
                data=form_data,
            )
            if resp.status_code != 200:
                raise VoiceError(f"groq stt failed: HTTP {resp.status_code}")
            body = resp.json()
        return {
            "text": str(body.get("text") or "").strip(),
            "language": language,
            "provider": self.name,
            "model": self.model,
        }

    async def tts_stream(self, *, text: str, language: str) -> AsyncIterator[bytes]:
        raise VoiceError("groq_whisper_has_no_tts")
        yield b""  # pragma: no cover - makes this an async generator

    async def mint_stt_token(self) -> dict[str, Any]:
        raise VoiceError("groq_whisper_has_no_browser_tokens")


# --------------------------------------------------------------------------- #
# Registry / selection
# --------------------------------------------------------------------------- #
_STT_ORDER = ("groq_whisper", "elevenlabs")
_TTS_ORDER = ("elevenlabs",)  # Georgian TTS only exists on ElevenLabs today


def _all_providers() -> dict[str, Any]:
    return {"elevenlabs": ElevenLabsProvider(), "groq_whisper": GroqWhisperProvider()}


def select_stt_provider(preferred: str = "") -> Any | None:
    """Resolve an STT provider. `preferred` comes from the request or env."""
    providers = _all_providers()
    want = (preferred or os.getenv("VOICE_STT_PROVIDER", "auto")).strip().lower()
    if want in ("none", "off"):
        return None
    if want not in ("", "auto"):
        provider = providers.get(want)
        if provider and provider.configured:
            return provider
        logger.warning("voice: requested STT provider %r is not configured", want)
    for name in _STT_ORDER:
        if providers[name].configured:
            return providers[name]
    return None


def select_tts_provider(preferred: str = "") -> Any | None:
    providers = _all_providers()
    want = (preferred or os.getenv("VOICE_TTS_PROVIDER", "auto")).strip().lower()
    if want in ("none", "off"):
        return None
    if want not in ("", "auto"):
        provider = providers.get(want)
        if provider and provider.configured:
            return provider
        logger.warning("voice: requested TTS provider %r is not configured", want)
    for name in _TTS_ORDER:
        if providers[name].configured:
            return providers[name]
    return None


def provider_matrix() -> dict[str, Any]:
    """For /api/voice/health: which providers exist and whether they're usable."""
    return {name: p.health() for name, p in _all_providers().items()}
