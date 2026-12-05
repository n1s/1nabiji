"""Voice provider switching (app/voice/providers.py).

No network: providers are constructed with explicit keys and we assert on
selection + guards only. The Georgian model guard is the important one — a
non-ka model must never be used for Georgian text.
"""

from __future__ import annotations

import pytest

from app.voice.providers import (
    GEORGIAN_TTS_MODELS,
    ElevenLabsProvider,
    GroqWhisperProvider,
    VoiceError,
    select_stt_provider,
    select_tts_provider,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (
        "ELEVENLABS_API_KEY",
        "OPENAI_API_KEY",
        "VOICE_STT_PROVIDER",
        "VOICE_TTS_PROVIDER",
        "ELEVENLABS_MODEL",
        "ELEVENLABS_VOICE_ID",
    ):
        monkeypatch.delenv(var, raising=False)


def test_nothing_configured_selects_none() -> None:
    assert select_stt_provider() is None
    assert select_tts_provider() is None


def test_groq_only_gives_stt_but_no_tts(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "gsk_live_key")
    stt = select_stt_provider()
    assert stt is not None and stt.name == "groq_whisper"
    assert select_tts_provider() is None  # Groq has no TTS


def test_elevenlabs_only_serves_both(monkeypatch) -> None:
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_real_key")
    assert select_stt_provider().name == "elevenlabs"
    assert select_tts_provider().name == "elevenlabs"


def test_both_configured_prefers_groq_for_stt_eleven_for_tts(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "gsk_live_key")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_real_key")
    assert select_stt_provider().name == "groq_whisper"
    assert select_tts_provider().name == "elevenlabs"


def test_per_request_override(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "gsk_live_key")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_real_key")
    assert select_stt_provider("elevenlabs").name == "elevenlabs"
    assert select_stt_provider("groq_whisper").name == "groq_whisper"


def test_env_override_beats_default_order(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "gsk_live_key")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_real_key")
    monkeypatch.setenv("VOICE_STT_PROVIDER", "elevenlabs")
    assert select_stt_provider().name == "elevenlabs"


def test_unknown_provider_falls_back_to_auto(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "gsk_live_key")
    assert select_stt_provider("does-not-exist").name == "groq_whisper"


def test_placeholder_keys_are_not_configured(monkeypatch) -> None:
    monkeypatch.setenv("ELEVENLABS_API_KEY", "your_key_here")
    assert ElevenLabsProvider().configured is False
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder")
    assert GroqWhisperProvider().configured is False


def test_georgian_guard_rejects_non_ka_model(monkeypatch) -> None:
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_real_key")
    monkeypatch.setenv("ELEVENLABS_MODEL", "eleven_turbo_v2_5")
    provider = ElevenLabsProvider()
    assert provider.georgian_capable is False

    async def _drain() -> None:
        async for _ in provider.tts_stream(text="გამარჯობა", language="ka"):
            pass

    import asyncio

    with pytest.raises(VoiceError, match="cannot speak Georgian"):
        asyncio.run(_drain())


def test_georgian_models_set_matches_verified_list() -> None:
    assert GEORGIAN_TTS_MODELS == {
        "eleven_v4",
        "eleven_v4_turbo",
        "eleven_v3",
        "eleven_v3_conversational",
    }


def test_health_reports_both_providers(monkeypatch) -> None:
    from app.voice.service import voice_service

    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_real_key")
    health = voice_service.health()
    assert health["tts_provider"] == "elevenlabs"
    assert set(health["providers"]) == {"elevenlabs", "groq_whisper"}
    assert health["providers"]["elevenlabs"]["georgian_capable"] is True


def test_prepare_speech_text_strips_emojis_and_expands_lari() -> None:
    from app.voice.providers import prepare_speech_text

    assert prepare_speech_text("✅ გადახდილია: 6.69 ₾.", "ka") == "გადახდილია: 6.69 ლარი."
    assert prepare_speech_text("🛡️ Paid 10.50 ₾", "en") == "Paid 10.50 GEL"
    assert prepare_speech_text("↩ Оплачено 5 ₾", "ru") == "Оплачено 5 лари"


def test_groq_default_stt_model_is_whisper_large_v3(monkeypatch) -> None:
    monkeypatch.delenv("AGENT_STT_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "gsk_live_key")
    assert GroqWhisperProvider().model == "whisper-large-v3"


def test_edge_tts_fallback_used_when_elevenlabs_fails_401(monkeypatch) -> None:
    import asyncio
    from app.voice.providers import EdgeTTSProvider
    from app.voice.service import voice_service

    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_real_key")

    async def _failing_eleven(self, *, text: str, language: str):
        raise VoiceError("tts failed: HTTP 401: detected_unusual_activity")
        yield b""

    async def _fake_edge(self, *, text: str, language: str):
        assert language == "ka"
        assert "ლარი" in text
        yield b"ID3fake_mp3_georgian"

    monkeypatch.setattr(ElevenLabsProvider, "tts_stream", _failing_eleven)
    monkeypatch.setattr(EdgeTTSProvider, "tts_stream", _fake_edge)

    async def _collect() -> bytes:
        stream = await voice_service.tts_stream(text="✅ გადახდილია 6.69 ₾", language="ka")
        assert stream is not None
        return b"".join([c async for c in stream])

    assert asyncio.run(_collect()) == b"ID3fake_mp3_georgian"


def test_tts_stream_respects_none_override(monkeypatch) -> None:
    import asyncio
    from app.voice.service import voice_service

    monkeypatch.setenv("VOICE_TTS_PROVIDER", "none")
    stream = asyncio.run(voice_service.tts_stream(text="გამარჯობა", language="ka"))
    assert stream is None
