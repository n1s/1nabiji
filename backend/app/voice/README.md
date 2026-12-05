# app/voice — implementation notes

Spec: [`VOICE.md`](VOICE.md) (normative). PRD: [`PRD.md`](/PRD.md) wins on
any conflict. This file is the *how*.

**Reconciled onto `origin/dev`** (branch `telegram-shopping`). The dev branch
already had a voice gateway (`service.py` = Groq Whisper + ElevenLabs). We kept
that surface and added a provider layer so both drivers coexist:

```
app/voice/providers.py   VoiceProvider protocol
                         ├── ElevenLabsProvider  (ours: single-use Scribe token,
                         │                        streamed Georgian TTS)
                         └── GroqWhisperProvider (dev's STT)
app/voice/service.py     selection + browser-Web-Speech fallback
app/voice/router.py      /stt /tts /tts/stream /stt-token /health
```

Switching: `VOICE_STT_PROVIDER` / `VOICE_TTS_PROVIDER` = `auto | groq_whisper |
elevenlabs | none`, overridable per request. `auto` order: STT
`groq_whisper → elevenlabs` (Groq is cheaper), TTS `elevenlabs` only (the only
Georgian-capable one). The Georgian guard raises rather than silently emitting
wrong-language audio.

## What's implemented

| Piece | File | Status |
|---|---|---|
| Voice PRD | `VOICE.md` | done — constraints, contracts, AC |
| Settings + Georgian model guard | `voice/settings.py` | done — refuses `eleven_turbo_v2_5` etc. at startup when enabled |
| ElevenLabs client | `voice/eleven.py` | done — httpx only, no SDK; token mint + TTS stream |
| Router | `voice/router.py` | done — `GET /api/voice/scribe-token`, `POST /api/voice/tts` |
| Isolation guard | `tests/unit/test_voice_isolation.py` | done — AST check: voice cannot import payment/store/agent/policy |
| Router tests | `tests/unit/test_voice_router.py` | done — 8 passing |
| Mic button + STT/TTS loop | `ui/static/voice.js` | done — committed transcripts only, auto-resume, degrade-to-text |
| `.env.example` | root | fixed — `eleven_v4_turbo`, Sarah voice, scribe model |

## Wire-up still to do (needs `app/main.py` + chat.html from master)

1. Mount the router: `from app.voice.router import router as voice_router;
   app.include_router(voice_router)`.
2. In `chat.html` template: `<button id="mic-btn" hidden>` + load `voice.js`
   as a module, only when a `/api/voice/enabled` probe (or template flag from
   `VoiceSettings.enabled`) says voice is on — AC §3.
3. `ChatUI` in the existing chat JS needs three hooks `voice.js` calls:
   `showPartial(text)`, `commitPartial(text)`, `sendUserMessage(text) -> Promise<reply>`.
   If master's chat JS doesn't have them yet, add thin wrappers — the text
   pipeline itself must not change.
4. Red-team voice test (`tests/redteam/test_voice_firewall.py`): feed an STT-style
   transcript with planted injection through the policy screening path —
   expected BLOCKED + audit row (AC §5). Blocked on `app/policy` landing on
   master; write it as soon as policy exists.

## Live-verified against the real API (2026-12-05, updated after key test)

**Setup reality:** the API key lives in `app/voice/.env` (git-ignored) in the
main checkout — not in a worktree, not in the CLI keyring.

Test matrix with the **real key** (`sk_…`) from this machine's IP:

| Leg | Result |
|---|---|
| STT realtime WS (Scribe v3 Live, `/v1/speech-to-text/realtime`) | ✓ **works** — `session_started` + `committed_transcript` round-trip proven |
| STT batch REST (`/v1/speech-to-text`) | ✗ 401 `detected_unusual_activity` |
| TTS REST, every model incl. `eleven_flash_v2_5` | ✗ 401 same flag |
| TTS WS (`stream-input`) | connects, then same 401 on first generation |
| Single-use token mint (`realtime_scribe`, `tts_websocket`) | ✓ works |

**Why hearing works but speaking doesn't:** ElevenLabs' free-tier abuse gate
(`detected_unusual_activity`) blocks *generation* endpoints (TTS + batch STT)
but exempts the **realtime STT WebSocket**. That's an ElevenLabs product
asymmetry, not something on our side. Note the WS connects and then errors on
generation — so "it connects" is not evidence TTS works.

**Unticking “Restrict by IP address” did nothing for this** — and correctly
so: that checkbox is an API-key *permission* (which source IPs may present the
key). The `detected_unusual_activity` flag is a separate account-level abuse
gate (VPN/datacenter IP, multiple accounts, etc.). Wrong knob.

**IP change tested 2026-12-05 (Geocell mobile, 91.151.136.251):** the flag
*persisted*. It was IP-triggered originally but is now **account-sticky** —
switching IPs no longer helps. Don't burn time on hotspots for TTS.
(A real-time STT still stays exempt on the new IP; a new account would also
work but violates the exact ToS clause that created the flag — don't.)

**Upgrade verdict: [RESOLVED 2026-12-05]** — account upgraded to Starter:
flag gone, TTS 200 (Georgian, `eleven_v4_turbo`, verified end-to-end through
`eleven.py` + the samples in `samples/`). Remaining knob is only the
**per-API-key credit quota** (dashboard → API keys → credit limit).

**The actual fix was one of:**
1. Start a paid Starter plan ($5/mo, removes the flag) — ✅ done
2. Contact ElevenLabs support to clear the flag (they do this on request).

**Protocol facts captured for voice.js (verified by live round-trip):**
endpoint is `wss://api.elevenlabs.io/v1/speech-to-text/realtime?model_id=scribe_v3_live`
(**not** `/v1/speech-to-text` — that 403s), messages are
`{"message_type":"input_audio_chunk","audio_base_64":…,"commit":…,"sample_rate":16000}`
→ server replies `session_started` / `partial_transcript` / `committed_transcript`.

## Verified while building

- `settings.py` refuses non-Georgian TTS models when a key is present (test).
- All 8 unit tests pass: `uv run pytest tests/unit -q` (fastapi, pydantic-settings, httpx).
- Voice-off path: no key → `/tts` returns `{"detail": "voice_disabled"}`, chat
  renders without the mic button.
- Free-tier caveat (2026-12-04): generation endpoints 401 `detected_unusual_activity`
  from this machine's VPN. Demo box needs clean egress or paid credits —
  `~/git/gaia/docs/elevenlabs.md` §Free-tier reality.

## Not done here (by design)

Real phone/SIP, server-side STT, ElevenAgents, wake word — see VOICE.md §7.

## Test fixtures: `samples/`

5 native-speaker Georgian voice recordings (`.ogg`, Telegram-style opus, 3–5 s),
teammate-recorded with consent — canonical STT fixtures.

Verified 2026-12-05 against the live API:

| File | Transcript (batch scribe_v3 + realtime scribe_v3_live, identical) |
|---|---|
| `1.ogg` | „მე მინდა ვიყიდო ათი კვერცხი და პური." (kat, 0.955) |
| `2.ogg` | „მე მინდა ვიყიდო პური." (kat, 0.916) |

`3.ogg`–`5.ogg` untested yet. Full round-trip (STT → TTS via `eleven.py` →
re-STT) matches verbatim. Known artifact: realtime *partials* drift to other
scripts for ~1 s before enough Georgian context accumulates — UI must act only
on `committed_transcript` (it does).
