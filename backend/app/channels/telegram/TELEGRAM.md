# TELEGRAM.md — PRD for the Telegram channel

Read `PRD.md`, `AGENTS.md`, and `contracts/app_contracts/schemas.py` first — this
document extends them, it does not replace them. Where this file and PRD.md
conflict, PRD.md wins. Same relationship to the core as `backend/app/voice/VOICE.md`.

## 1. Objective

Telegram is the **second conversation channel** next to the web `/chat` page.
The parent (or any family member) talks to a Telegram bot in Georgian; the bot
runs the same agent → policy pipeline as `/chat` and answers in text.
**Telegram adds zero new trust surface** — it is an I/O layer, exactly like
voice.

Why Telegram matters for this product (README §1): the parent may not manage a
browser, but very likely has Telegram — it is the default messaging app in
Georgia. A bot the daughter adds once gives the parent a familiar, accessible
interface with no web UI at all.

## 2. Constraints (normative)

1. **Text stays the spine.** Telegram messages are text in → text out through
   the *same* agent and policy pipeline as `/chat`. There is no Telegram-only
   code path to money.
2. **`backend/app/channels/telegram` must never import `app.payment` or `app.store`
   business logic.** It calls the same contract functions the web channel
   calls (`app.contracts` schemas + the agent/policy service layer). Guardrail
   test: `tests/unit/test_telegram_isolation.py` (mirrors
   `tests/unit/test_voice_isolation.py`).
3. **Payments are NOT Telegram Payments.** Telegram's native Payments API
   (sendInvoice / pre_checkout_query) requires a Telegram-registered provider
   (Stripe et al.) and does not support Georgian banks / GEL sandboxes
   (see `~/git/gaia/docs/telegram/README.md`). Money flow is unchanged:
   agent → `policy.evaluate_and_execute` → sandbox adapter. Telegram only
   *displays* the outcome.
4. **Bot token is a secret.** `TELEGRAM_BOT_TOKEN` lives in `.env`, never in
   code or logs. Whitelist enforcement (§4) is done by chat/user id, which is
   not secret but is authorization for this single-household demo.
5. **Every policy decision is audit-logged** with `channel: "telegram"` in the
   audit entry — the family must be able to see which channel a request came
   from.
6. **Degradation:** if `TELEGRAM_BOT_TOKEN` is unset, the Telegram channel is
   simply not mounted; web `/chat` is unaffected. No crash at startup.

## 3. Architecture: channel as a bridge, not a second brain

```
Telegram  ⇄  aiogram (this module)  ⇄  same agent/policy service layer as /chat
(parent)      bridge.py + handlers       (app.agent → app.policy → app.payment)
```

The channel module owns only:
- transport (long polling in dev, webhook in prod),
- Telegram-specific UX (commands, keyboards, FSM confirm flow),
- formatting Georgian replies for Telegram (HTML mode, chunking at 4096 chars).

It owns **none** of: catalog logic, mandate logic, firewall, payments.

The core exposes a service layer (`backend/agent` service layer-style callables) that both
`/chat` (FastAPI route) and `bridge.py` call. If that layer does not exist yet
when you implement, create the thinnest version: `handle_user_text(text,
channel) -> {reply_text, decision?}` living in `app/agent`, and have both
channels call it. Do not duplicate the agent loop inside this module.

## 4. Access model (single-household demo)

- `TELEGRAM_ALLOWED_CHAT_IDS` and `TELEGRAM_ALLOWED_USERNAMES` (comma-separated,
  `@` optional) — only these are served. The two lists are OR-ed. Usernames are
  the practical handle for a household ("@wtpwp"), chat ids are the stable one
  (usernames can change). Both empty = refuse everyone.
- Unknown senders get one polite Georgian refusal and are logged
  (`audit_logs`, reason `unauthorized_channel`).
- This is demo-grade authorization, consistent with `/chat` having no auth in
  the MVP. Production needs Telegram Login Widget + session binding; out of
  scope (README §13 roadmap).

## 5. UX contract (Georgian)

| Element | Contract |
|---|---|
| `/start` | Georgian greeting + what the bot can do + mandate status if present. Sets FSM to `idle`. |
| `/status` | Today's spend, remaining mandate budget, pending approvals count. |
| `/help` | Same text as `/start`, shorter. |
| Free text | Forwarded to the agent pipeline (search / add to cart / ask). |
| Confirm step | Before `submit_payment_intent`: cart is read back as a numbered list + total, with inline keyboard [✅ დიახ] [❌ არა]. Only explicit ✅ sends the intent to policy. |
| Decision reply | `AUTO_APPROVED` → confirmation + order id. `AWAITING_APPROVAL` → "ოჯახის დადასტურება ესაჭიროება" + note that the daughter's page/Telegram will approve. `BLOCKED` → reason in Georgian, no blame language. |
| Approval push (read-only, stretch) | If the family member also uses Telegram, pending approvals can be mirrored as buttons; the actual approval still flows through the same policy state machine. Do not implement a Telegram-only approval path in this branch. |
| Errors | Friendly Georgian message, never a stack trace; error details go to the audit log. |

Message formatting: `parse_mode=HTML`, replies chunked at 4096 chars.
Long agent replies are split on paragraph boundaries.

## 6. Module spec

```
app/channels/telegram/
  __init__.py
  settings.py     # TelegramSettings: bot token, allowed chat ids, mode (poll|webhook), base url
  bridge.py       # build_dispatcher(), webhook_mount(app), polling_task(bot, dp)
  handlers.py     # /start /help /status + free-text + confirm-callback handlers
  fsm.py          # GroceryStates: idle → shopping → confirm
  README.md       # implementation notes (mirrors app/voice/README.md)
```

- **Dev mode (default):** long polling, run as a FastAPI lifespan task so one
  process serves web + bot.
- **Prod mode (`TELEGRAM_MODE=webhook`):** mount aiogram's webhook handler on
  the FastAPI app (pattern: `~/git/gaia/docs/aiogram/examples/echo_bot_webhook.py`
  adapted from aiohttp to FastAPI; docs: `~/git/gaia/docs/aiogram/docs/dispatcher/webhook.rst`).
  Public URL during dev: `cf tunnels quick-start http://127.0.0.1:8000`.
- Dependency: `aiogram>=3.34` (pinned in `pyproject.toml`). Vendored docs:
  `~/git/gaia/docs/aiogram/` — FSM pattern in
  `docs/dispatcher/finite_state_machine/`, real API in source docstrings.

### `.env` additions

```
TELEGRAM_BOT_TOKEN=            # from @BotFather; unset = channel disabled
TELEGRAM_MODE=poll             # poll | webhook
TELEGRAM_WEBHOOK_BASE_URL=     # required when mode=webhook
TELEGRAM_ALLOWED_CHAT_IDS=     # comma-separated chat ids (stable)
TELEGRAM_ALLOWED_USERNAMES=    # comma-separated @usernames, @ optional (practical)
                               # OR-ed with the ids; both empty = refuse all (log)
```

## 7. Acceptance criteria (this branch)

1. `/start` in an allowed chat replies in Georgian and shows mandate status.
2. Free text "დამიძებინე პური" produces a product search + cart proposal via
   the same agent pipeline as `/chat` (no duplicated logic in the channel).
3. Confirm step: cart is read back with total; only the inline ✅ submits a
   `PaymentIntent` to policy; ❌ cancels and logs.
4. Over-limit order from Telegram escalates to `AWAITING_APPROVAL` and appears
   on the `/approve` web page (identical to typed input — one test).
5. Red-team: a Telegram message with the planted injection text is blocked by
   the firewall and audit-logged with `channel: "telegram"` (test included).
6. Message from a non-whitelisted chat is refused politely and logged; no
   pipeline call happens.
7. With `TELEGRAM_BOT_TOKEN` unset, app starts fine and `/chat` is unaffected.

## 8. Test plan

- `tests/unit/test_telegram_isolation.py`: `app.channels.telegram` must not
  import `app.payment` or `app.store` (mirrors the voice guardrail).
- `tests/unit/test_telegram_handlers.py`: handlers with a mocked Bot/API
  (`aiogram` testable session, `~/git/gaia/docs/aiogram/docs/dispatcher/testing.rst`):
  `/start` text, whitelist refusal, confirm-callback → policy call, chunking
  of long replies.
- `tests/redteam/test_telegram_firewall.py`: injection text through the
  Telegram handler is blocked + logged with channel tag.
- Manual: DEMO scenario 2 & 3 performed from a real Telegram client.

## 9. Out of scope for this branch

Telegram Payments / sendInvoice, Telegram Login Widget, group-chat features,
voice notes (audio messages) — voice stays in `app/voice` via the web page;
audio-message support would route through the same STT layer later.
Bot push notifications for approvals beyond the stretch goal in §5.
