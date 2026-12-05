# VOICE.md — PRD for the voice layer (Phase 3)

Read `PRD.md` and `AGENTS.md` first — this document extends them, it does not
replace them. Where this VOICE.md and PRD.md conflict, PRD.md wins.

> Spec lives at `app/voice/VOICE.md` — this is the normative voice PRD.
> Implementation notes: [`README.md`](README.md) in this directory.

## 1. Objective

Add Georgian voice I/O to the existing text chat on `/chat`: the parent speaks,
the agent hears (STT), the agent's Georgian reply is spoken back (TTS).
**Voice is an I/O layer only** — it adds zero new trust surface. The text
pipeline (agent → policy → payment) is untouched and remains the only path
money can flow through.

## 2. Constraints (normative)

1. **Text stays the spine.** Every spoken turn is: `audio → text → /api/chat →
   reply text → audio`. No voice path bypasses the firewall or policy module.
   STT output is screened exactly like typed input.
2. **`app/voice` never imports `app.payment` or `app.store` business logic** —
   it only proxies ElevenLabs I/O and mints tokens. Same isolation rule the
   agent has.
3. **The ElevenLabs API key never leaves the server.** The browser gets
   15-minute single-use tokens only (`tokens` scope: `realtime_scribe`).
4. **Voice is not authentication** (PRD §12): no action with money consequences
   is authorized by voiceprint. The mandate + family approval remain the
   authorization mechanism.
5. Audio is transient: do not persist user recordings. Transcripts go to the
   audit log only where policy already logs them.
6. Fallback: `/chat` typing always works. If voice fails, the UI degrades to
   text silently — demo cannot be killed by ElevenLabs downtime.

## 3. Why this shape (decided, don't re-litigate)

Verified against the vendored docs (`~/git/gaia/docs/elevenlabs/`):

- **Georgian TTS requires `eleven_v4` / `eleven_v4_turbo` / `eleven_v3*`.**
  Flash/Turbo v2.5 models do not cover `ka`. (live `models list`, 2026-12-04)
- **The realtime TTS WebSocket does not support v3/v4** → a single
  bidirectional voice socket cannot speak Georgian. HTTP streaming with
  `eleven_v4_turbo` is the supported path: time-to-first-audio ≈ first-chunk
  synthesis (~200–400 ms) + network. Acceptable for a patient grocery dialog.
- **STT**: client-side `useScribe` (React) or plain `@elevenlabs/client` JS,
  model `scribe_v3_live`, WebSocket, partial + committed transcripts.
  Single-use token from the server.
- **Managed ElevenAgents platform: rejected** — conversation logic (mandate
  gate, firewall) is the product; keeping it in our FastAPI keeps the PRD
  module contract and the security story demonstrable.

## 4. Module spec: `app/voice`

```
app/voice/
  __init__.py
  router.py        # FastAPI APIRouter: GET  /api/voice/scribe-token
                   #                  POST /api/voice/tts  {text} -> audio/mpeg stream
  eleven.py        # Thin async client: token mint + TTS HTTP streaming.
                   # Reads ELEVENLABS_* from env. Never logs keys.
  settings.py      # VoiceSettings: pydantic-settings, validated at startup.
```

### Endpoints

| Endpoint | Contract |
|---|---|
| `GET /api/voice/scribe-token` | 200 `{token, expires_at}` — minted server-side via `tokens.singleUse.create("realtime_scribe")`. 429 + audit log on mint failure. No auth in MVP (single-household demo); add session auth in production. |
| `POST /api/voice/tts` | Body: `{"text": str}` (1–2000 chars, Georgian). 200 → `audio/mpeg` streamed. Model: `ELEVENLABS_MODEL` (default `eleven_v4_turbo`). `voice_id` from env. Errors → plain text status, never a stack trace. |

### Frontend (`app/ui/static/voice.js`, loaded only on `/chat`)

```
[mic button]
  └→ useScribe({ modelId: "scribe_v3_live", onCommittedTranscript })
       committed text → POST /api/chat          (existing text endpoint)
       reply text      → POST /api/voice/tts    → <audio autoplay>
```

- Mic button states: idle → listening → thinking (while `/api/chat` runs) →
  speaking (audio playing). Button click while speaking stops playback
  (poor-man's barge-in).
- Show the committed transcript in the chat log as a normal user message —
  the parent sees what the agent heard before it acts.
- All fetches time-limited; on any voice error, log to console and keep chat
  text-only. Voice never blocks the flow.

### `.env` additions (and one fix)

```
ELEVENLABS_API_KEY=
ELEVENLABS_MODEL=eleven_v4_turbo     # FIX: was eleven_turbo_v2_5 — no Georgian
ELEVENLABS_VOICE_ID=EXAVITQu4vr4xnSDxMaL   # Sarah, premade (library is API-blocked on free tier)
ELEVENLABS_STT_MODEL=scribe_v3_live
```

## 5. Acceptance criteria (on the `voice` branch)

1. Mic button on `/chat` produces Georgian text in the chat log via Scribe
   (committed transcripts only, not partials).
2. Agent reply is spoken as streaming audio; mic auto-resumes after playback.
3. Typed input still works at every point; if `ELEVENLABS_API_KEY` is unset,
   `/chat` renders without the mic button (feature-flagged).
4. An over-limit voice order still escalates to `/approve` — policy path is
   exercised identically for voice and typed input (test included).
5. Red-team #1 (planted injection) blocks identically when the request came
   via voice (test included: STT text goes through the same firewall).
6. No audio files are written to disk anywhere; no API key appears in any
   response, log line, or the browser.

## 6. Test plan

- `tests/unit/test_voice_router.py`: token endpoint (mock client), TTS happy
  path, char-limit validation, feature flag off → 404/hidden.
- `tests/unit/test_voice_isolation.py`: **import-linter style assert** —
  `app.voice` must not import `app.payment` or `app.store` (guards PRD §2).
- `tests/redteam/test_voice_firewall.py`: voice-origin transcript with planted
  injection is blocked, audit-logged.
- Manual: 2-minute Georgian conversation script in DEMO.md (happy path,
  over-limit escalation spoken back, injection blocked).

## 7. Out of scope for this branch

Real phone/SIP integration, Twilio, ElevenAgents, server-side STT streaming
(those need the realtime TTS WS to gain Georgian support), wake word,
speaker authentication, multilingual turns.
