# 1nabiji — client protocol

Everything an Android client needs to talk to the monolith. Written against the
deployed build, not against the models: every status code, header and byte
sequence below was captured from `https://dev.heybatumi.com`.

- **Base URL:** `https://dev.heybatumi.com`
- **Transport:** HTTPS only, UTF-8 JSON (`application/json`) except where noted
- **Georgian text** travels as raw UTF-8, *not* `\u10d9`-escaped. Any JSON parser
  handles it; a hand-rolled one will not.
- **No cookies are required.** All client state is in the request body.

---

## 1. Authentication

The public demo sits behind one shared password. Two ways in; an Android client
should prefer Basic auth because it is stateless.

### Basic auth (recommended for apps)

```
Authorization: Basic base64("<user>:<password>")
```

Every request. `401` with `WWW-Authenticate: Basic realm="1nabiji"` on failure.

### Cookie (what the browser page uses)

```
POST /unlock        Content-Type: application/x-www-form-urlencoded
                    body: password=<password>

303 -> Set-Cookie: 1nabiji_access=<issued_at>.<hmac>; HttpOnly; Path=/; ...
```

Send `Cookie: 1nabiji_access=...` on later requests. The cookie is an HMAC over
its issue time, valid 7 days by default, and is derived from the password — it
is not a session store, so there is nothing to refresh.

### What is exempt from auth

| Path | Why |
|---|---|
| `/health` | load balancers and uptime checks |
| `/login`, `/unlock`, `/logout`, `/static` | the login page itself |
| `/api/channels/telegram/*` | Telegram pushes biometric approvals here |
| `/docs`, `/openapi.json` | interactive API docs |

Everything else — including `/agent/*` — returns `401` without credentials.

### Rate limiting

`60 requests/min` per client IP, with a burst allowance of 20 (capacity 80 in a
sliding 60 s window; measured tripping at ~58 in a hot loop). Exceeding it
returns **`429`** with a `Retry-After` header. A voice turn costs 2–3 requests
(`/agent/stt`, `/agent/chat/stream`, maybe `/api/voice/tts/stream`), so budget
roughly 15 turns per minute. **Back off on `429` rather than retrying hot** — the
limit is a cost guard for paid STT/TTS and LLM calls, not a bug.

---

## 2. The one call that matters: a chat turn

`POST /agent/chat` (blocking) or `POST /agent/chat/stream` (server-sent events).
Both accept the same body and produce the same final payload.

> **Use `/agent/chat/stream`.** The blocking route is silent for the entire turn
> — measured at 4 s on a good turn and 12 s under load — and in a voice UI that
> silence has no spinner to explain it. The stream sends a short spoken
> acknowledgement in ~0.3 s.

### Request body

```jsonc
{
  "session_id": "senior_7f3a1c",     // your conversation id; reuse across turns
  "message": "ერთი პური მინდა",       // required, 1..2000 chars
  "language": "auto",                // "auto" | "ka" | "ru" | "en"
  "channel": "web_chat",             // "web_chat" | "phone_call" | "telegram" | "api"
  "user_id": "parent_tbilisi_nino",  // who the money belongs to; see §2.2
  "mandate_id": null,                // omit on the first turn; echo it back later
  "preferred_rail": "tbc_sandbox_gel", // or "solana_x402_escrow"; omit for default
  "confirm_intent": false,           // true only when the user says "yes, pay"
  "delivery_address": "Tbilisi, Rustaveli Ave 12",
  "checkout_mode": "recurring",      // or "hosted_url"
  "simulate_bank_error": "none",     // demo lever: "insufficient_funds" etc.
  "raw_stt_text": "ერთი პური მინდა"   // optional: what STT heard, for audit
}
```

Only `message` is required. `session_id` defaults to `default_senior`, which is
a *shared* session — always send your own.

### 2.1 Turn lifecycle

A shopping request is **two turns**, and the second one moves money:

```
turn 1  message="ერთი პური მინდა"   confirm_intent=false
        -> basket filled, awaiting_confirmation=true, policy_decision=null
        -> SHOW THE BASKET. Nothing has been charged.

turn 2  message="დიახ, დაადასტურე"  confirm_intent=true
        -> policy_decision=APPROVED, payment_status=Succeeded, pay_id, order_id
```

`awaiting_confirmation: true` is the signal to render a confirm button.
`confirm_intent: true` **without** a preceding basket does nothing useful — the
agent has no cart to pay for.

Never auto-set `confirm_intent`. It is the human's yes.

### 2.2 `user_id` and the daily budget

The Guard enforces a per-family daily cap keyed by the **mandate**, and one
mandate exists per `(principal, beneficiary, rail)`. So:

- every client using the same `user_id` **shares one budget**;
- the agent's own mandate creation asks for `max_orders_per_day: 5` (the
  `AP2Mandate` model default is 2, so a mandate created by another path may be
  stricter);
- exhausting it blocks further orders for the rest of the UTC day with
  `policy_decision: "BLOCKED"` and
  `reason: "Blocked by Guard: max_orders_per_day_exceeded:5/5"`.

This is a safety feature, not an error. Surface `reason` to the user verbatim.

---

## 3. `POST /agent/chat/stream` — SSE wire format

```
Content-Type: text/event-stream
Cache-Control: no-cache
X-Accel-Buffering: no
```

Frames are separated by a **blank line** (`\n\n`). Verified on the wire:

```
event: stage\ndata: {"stage": "heard", "say": "კარგი, მოვისმინე."}\n\n
event: stage\ndata: {"stage": "cart",  "say": "კალათა მზადაა."}\n\n
event: reply\ndata: { ...the full chat response... }\n\n
```

### Event types

| `event` | Payload | Meaning |
|---|---|---|
| `stage` | `{"stage": "heard"\|"search"\|"cart", "say": "<text>"}` | Speak `say` now. Progress only. |
| `reply` | full chat response (§4) | The answer. Always the last frame. |
| `error` | `{"error": "<message>"}` | Turn failed. Show something; do not hang. |

Rules that matter:

- **`stage` is not content.** Do not append it to the transcript, do not let it
  overwrite the reply. It exists to fill silence.
- **`reply` is authoritative** and carries the basket, `cart_id`, payment status.
  Only render money from it.
- **Never wait for the connection to close** — read frames until you see `reply`
  (or `error`) and stop.
- A stage can arrive *after* the reply has started playing if you use TTS. Drop
  it rather than interrupting the answer.
- Timings observed: `heard` ≈ 0.3 s, `cart` ≈ 2–5 s, `reply` ≈ 4–13 s.

### Fallback

If `/agent/chat/stream` returns a non-200, or the response body is not readable
as a stream (an intermediate proxy buffering it), fall back to
`POST /agent/chat` with the same body. It returns the identical final payload
with no progress events.

---

## 4. The chat response

```jsonc
{
  "session_id": "senior_7f3a1c",
  "language": "ka",                  // language actually used
  "reply_ka": "2Nabiji … დავადასტურო?",
  "reply_en": "2Nabiji … shall I confirm?",
  "reply_ru": "",                    // may be empty
  "price_comparison_ka": "",         // human-readable store comparison
  "price_comparison_en": "",

  "mandate_id": "ap2_16cd2af2772a",  // send back on later turns
  "basket": {                        // null when there is no basket
    "cart_id": "cart_883fe29bdd50",
    "cart_hash": "b2e84af6…",        // server-computed; never invent this
    "merchant_id": "2nabiji_ge",
    "venue_slug": "2nabiji-tbilisi",
    "venue_name": "2Nabiji (Ori Nabiji) Tbilisi",
    "subtotal_gel": 1.10,
    "delivery_fee_gel": 2.50,
    "total_gel": 3.60,
    "delivery_address": "Tbilisi, Rustaveli Ave 12",
    "lines": [
      {
        "item_id": "5f8b6f8bdb1c13166fca5088",
        "name_ka": "პური თეთრი …", "name_en": "Bread white …",
        "quantity": 1,
        "unit_price_gel": 1.10,
        "line_total_gel": 1.10,
        "category": "grocery",
        "merchant_id": "2nabiji_ge",
        "venue_slug": "2nabiji-tbilisi"
      }
    ]
  },
  "awaiting_confirmation": true,     // render the confirm button

  "policy_decision": null,           // "APPROVED" | "BLOCKED" | null
  "reason": null,                    // human-readable guard reason; show it
  "hitl_request_id": null,           // set when family approval is required

  "pay_id": null,                    // set once charged
  "order_id": null,
  "payment_status": null,            // "Succeeded" | "Failed" | null
  "payment_rail": null,              // "tbc_sandbox_gel" | "solana_x402_escrow"

  "amount_usdc": null,               // Solana rail only
  "checkout_url": null,              // hosted_url checkout mode only
  "solana_tx_sig": null,
  "solana_explorer_url": null,
  "x402_trace": [],                  // 5-step x402 trace, Solana rail

  "quarantine_flagged_count": 0,     // products blocked by the injection firewall
  "quarantine_events": [],
  "tool_trace": [],                  // which tools ran; useful for debugging
  "graph_nodes": ["fetch_and_quarantine", "planner_reason"],
  "used_llm": true,
  "model": "qwen/qwen3.8-27b"
}
```

### Which field decides what

| Question | Field |
|---|---|
| What do I show as the message? | `reply_<language>` falling back to `reply_ka` |
| Is there a basket to review? | `basket != null` |
| Should I show a confirm button? | `awaiting_confirmation` |
| Was the order paid? | `payment_status == "Succeeded"` |
| Why was it refused? | `reason` — always show this to the user |
| Is a family member needed? | `hitl_request_id != null` |
| Do I need to open a browser? | `checkout_url != null` |

**`policy_decision` values**

- `APPROVED` — guard authorised it; payment executed in the same turn.
- `BLOCKED` — refused. `reason` says why (`max_orders_per_day_exceeded`,
  `daily_limit_exceeded`, `merchant_not_allowed`, `cart_hash_mismatch`, …).
- `null` — nothing to decide yet; this was a browsing turn.

---

## 5. Voice

Two independent paths. Use the server's; it is the one that understands Georgian.

### 5.1 Speech to text

```
POST /agent/stt        multipart/form-data
                       file=<audio bytes>     (required)
                       language=ka            (form field)

200 {"text": "ერთი პური მინდა", "language": "ka",
     "model": "whisper-large-v3", "used_stt": true}
```

Accepted audio: anything the provider takes — `audio/mpeg`, `audio/webm`,
`audio/ogg`, `audio/wav`. The client's own `Content-Type` is passed through.

Send the returned `text` as `message`, and also as `raw_stt_text` so the audit
trail records what was heard versus what was understood.

> **Known caveat on the deployed build:** the default STT provider is Groq
> Whisper, which mis-segments Georgian and returns `"ერთიპ ურიმინდა."` for this
> phrase. ElevenLabs Scribe transcribes it correctly. If your client depends on
> Georgian accuracy, use `/api/voice/stt` with `provider=elevenlabs` (§5.3), or
> ask the operator to set `VOICE_STT_PROVIDER=elevenlabs`.

### 5.2 Text to speech

Streaming (preferred — starts in ~0.5 s):

```
POST /api/voice/tts/stream     application/json
{"text": "დიახ, დავადასტურე.", "language": "ka", "provider": "auto"}

200  Content-Type: audio/mpeg   (raw MP3 bytes, chunked)
```

Buffered (simple, but you wait for the whole file):

```
POST /api/voice/tts            application/json
{"text": "...", "language": "ka", "provider": "auto"}

200 {"ok": true, "audio_base64": "<base64 MP3>", "mime_type": "audio/mpeg",
     "provider": "elevenlabs", "model": "eleven_v4_turbo", "language": "ka"}
```

`/api/voice/tts/stream` behaves differently when no provider is available: it
returns **`503`** (so a client can fall back before it starts reading bytes),
while the buffered `/api/voice/tts` returns a `200` with the browser-fallback
payload described below. Handle both.

Georgian requires the `eleven_v4*` family — the server rejects a non-Georgian
model with `503` rather than speaking mangled Georgian.

**`200` with `audio_base64: null` and `provider: "browser_webspeech_fallback"`**
means the server has no TTS provider (or was asked for one it does not have) and
is telling you to speak the text yourself:

```json
{"ok": true, "provider": "browser_webspeech_fallback", "language": "ka",
 "lang_bcp47": "ka-GE", "text": "x", "audio_base64": null, "mime_type": null}
```

It is a `200`, not an error — check `audio_base64` before trying to decode it,
and fall back to the platform synthesiser using `lang_bcp47`.

Strip emoji and replace `₾` with the spoken word (`ლარი` / `GEL` / `лари`)
before sending text to TTS; the server does some of this, but the client knows
its own voice better.

### 5.3 Provider selection

Both voice endpoints accept `provider`:

| Value | Effect |
|---|---|
| `auto` (default) | server's configured preference |
| `elevenlabs` | ElevenLabs (correct Georgian STT and TTS) |
| `groq_whisper` | Groq Whisper (STT only; cheaper, weaker on Georgian) |

`GET /api/voice/health` reports what is actually configured:

```json
{"ok": true, "stt_provider": "elevenlabs", "tts_provider": "elevenlabs",
 "providers": {"elevenlabs": {"configured": true, "georgian_capable": true, …},
               "groq_whisper": {"configured": true, …}},
 "georgian_tts_models": ["eleven_v3", "eleven_v4", "eleven_v4_turbo"],
 "supported_languages": ["ka", "ru", "en"]}
```

---

## 6. Session history

```
GET  /agent/sessions/{session_id}
     -> {"session_id": "...", "exists": true, "channel": "web_chat", ...}
     -> {"session_id": "...", "exists": false}        # unknown session

GET  /agent/history/{session_id}?limit=200
     -> {"session": {...} | null, "messages": [...], "exists": true}

GET  /agent/history?limit=30&offset=0&channel=web_chat
     -> paged list of sessions

POST /agent/history/{session_id}/end
     -> closes the session
```

Each message carries `latency_ms`, `intent_action`, `model`, `cart_id`,
`order_id`, `pay_id`, `policy_decision` and the `basket` snapshot — enough to
rebuild the whole conversation offline. Restore with
`GET /agent/history/{session_id}` on app start instead of replaying turns.

---

## 7. Health and readiness

```
GET /health                      # no auth required
200 {
  "ok": true, "version": "bd67e8d", "commit": "bd67e8d…",
  "mode": "modular_monolith",
  "modules": ["store", "policy_guard", "payment_flitt_tbc",
              "solana_devnet_rail", "agent_stage5_langgraph",
              "voice_whisper_elevenlabs", "telegram_biometry", "ui"],
  "agent_llm_configured": true, "flitt_enabled": true,
  "solana_mode": "devnet",
  "audit_chain": {"intact": true, "entries_count": 184}
}

GET /agent/health                # auth required; agent-specific
GET /api/voice/health            # auth required; provider matrix
```

`audit_chain.intact: false` means the guard's hash chain is broken — treat it as
a hard stop, not a warning.

---

## 8. Errors

All errors are JSON. Validation failures use FastAPI's shape:

```json
{"detail": [{"type": "missing", "loc": ["body", "message"],
             "msg": "Field required", "input": {"session_id": "x"}}]}
```

| Status | Meaning | What the client should do |
|---|---|---|
| `401` | missing/bad credentials | re-authenticate; do not retry blindly |
| `422` | body validation failed | bug — read `detail`, fix the request |
| `429` | rate limited | honour `Retry-After`, back off |
| `502` | upstream (LLM/STT) failed | retry once, then show an error |
| `503` | a voice provider is missing | use the client-side fallback |

A `200` with `policy_decision: "BLOCKED"` is **not** an error — the request was
understood and deliberately refused. Show `reason`.

---

## 9. Recommended Android flow

```
on app start
  GET /health                       -> is the service up, which version
  GET /agent/history/{session_id}   -> restore the conversation

on push-to-talk release
  POST /agent/stt (multipart)       -> text
  POST /agent/chat/stream           -> speak `stage.say` as they arrive,
                                       render on `reply`

on `awaiting_confirmation == true`
  show the basket + total, show a confirm button

on confirm pressed
  POST /agent/chat/stream {confirm_intent: true}
  -> on payment_status == "Succeeded": show the order
  -> on policy_decision == "BLOCKED": show `reason` verbatim
  -> on hitl_request_id != null: show "waiting for family approval"
```

Client-side rules worth encoding once:

1. Generate `session_id` per conversation; persist it. Do not reuse the default.
2. Echo `mandate_id` back on every turn once you have it.
3. Speak stages, render the reply, and **only trust the reply for money**.
4. Treat `reason` as user-facing copy. It is written for the parent, not for logs.
5. Expect 4 s turns; do not time out below 30 s. A payment turn can take 13 s.
6. Handle `429` with backoff — the demo is rate-limited per IP.

---

## 10. Complete example

```bash
# 1. a shopping turn, streamed
curl -N -u "$USER:$PASS" -X POST https://dev.heybatumi.com/agent/chat/stream \
  -H 'Content-Type: application/json' \
  -d '{
        "session_id": "senior_7f3a1c",
        "message": "ერთი პური მინდა",
        "language": "ka",
        "channel": "web_chat",
        "user_id": "parent_tbilisi_nino",
        "preferred_rail": "tbc_sandbox_gel"
      }'

# event: stage   {"stage":"heard","say":"კარგი, მოვისმინე."}
# event: stage   {"stage":"cart","say":"კალათა მზადაა."}
# event: reply   {"basket":{"total_gel":3.6,...},"awaiting_confirmation":true,...}

# 2. the human says yes
curl -N -u "$USER:$PASS" -X POST https://dev.heybatumi.com/agent/chat/stream \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"senior_7f3a1c","message":"დიახ, დაადასტურე",
       "confirm_intent":true,"mandate_id":"ap2_16cd2af2772a"}'

# event: reply   {"policy_decision":"APPROVED","payment_status":"Succeeded",
#                 "pay_id":"flitt_pay_1036073626","order_id":"ord_1ccc43a89497",
#                 "total": 3.60}
```

---

## 11. Security invariants a client must not try to bypass

These are enforced server-side; the notes exist so you do not build a UI that
appears to work and then fails at the guard.

- **The agent cannot pay.** It submits intents; the Guard decides. There is no
  endpoint that charges money directly.
- **Prices are the merchant's, not yours.** `cart_hash` and totals are computed
  server-side from the merchant's canonical cart. Sending your own total is
  ignored; a mismatch is blocked as tampering.
- **Idempotency is required** for payment and refund. Reuse of a key is a
  replay, not a second charge.
- **Refunds are capped** (`auto_refund_limit_gel`, default 25 GEL) and require
  the guard's token. There is no client-side refund shortcut.
- **Above `per_order_auto_limit_gel` (default 40 GEL)** the Guard demands family
  approval and returns `hitl_request_id`. No amount of confirming on the phone
  skips this.

---

*Last verified against build `bd67e8d` on `dev.heybatumi.com`. If a status code
or field here disagrees with the server, the server is right — check `/health`
for the deployed version and `GET /openapi.json` for the generated schema.*
