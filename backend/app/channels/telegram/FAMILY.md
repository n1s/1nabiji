# FAMILY.md — the daughter's control surface (Telegram UI PRD)

Extends `PRD.md` and `AGENTS.md`. Where this conflicts with `PRD.md`, `PRD.md`
wins. Sibling of `app/voice/VOICE.md` and `TELEGRAM.md`.

## 1. Who this is for

Two people, one bot:

| Actor | Telegram handle | Needs |
|---|---|---|
| **Parent** (beneficiary) | e.g. `@parent_ka` | order groceries by talking; see what was ordered; hear confirmation |
| **Daughter** (principal / mandate signer) | e.g. `@wtpwp` | set and change limits, block categories, choose shops, watch orders, approve big purchases with her fingerprint, see call transcripts, manage the card |

The parent must never see the daughter's screens and vice versa. Today's
channel serves only the parent; this document adds the daughter's side.

## 2. Hard rules

1. **Role is derived server-side from the allowlist, never from a button.** A
   user is `parent` or `principal` by matching `TELEGRAM_PRINCIPAL_USERNAMES`
   vs `TELEGRAM_ALLOWED_USERNAMES`. A parent tapping a principal callback gets
   refused and audit-logged.
2. **The daughter can only change what the mandate allows her to change.**
   Limits/categories/merchants are written through `guard`'s mandate API — the
   bot never mutates policy state directly and never re-signs a mandate on the
   client.
3. **Money-moving approvals require biometric confirmation** (Telegram
   `BiometricManager`, already implemented on this branch) for any order above
   the mandate's `per_order_auto_limit_gel`. No biometrics → no approval, no
   exceptions, no "approve anyway" button.
4. **Card data never touches Telegram.** The bot stores a *reference* to a
   payment instrument (Flitt `rectoken` / TBC card id) plus a mask. No PAN, no
   CVV, ever, in any message, callback payload, or log.
5. **Every change is audited** with `actor = channel:telegram:<role>` and the
   resulting mandate version.
6. **Transcripts are sensitive.** Only the principal can read them; they are
   redacted of card/address PII before display; retention follows
   `AUDIT_LOG_RETENTION_DAYS`.

## 3. Existing backend surface (do not rebuild)

Verified against the running monolith — most of the daughter's UI is already
backed by working endpoints:

| Need | Endpoint | Notes |
|---|---|---|
| Read mandate (limits, categories, shops) | `GET /guard/mandates/{id}` | `AP2Mandate` |
| Create / update mandate | `POST /guard/mandates` | `CreateMandateRequest` — has `daily_limit_gel`, `per_order_auto_limit_gel`, `auto_refund_limit_gel`, `max_orders_per_day`, `categories_allowed`, `categories_blocked`, `merchants_allowed`, `delivery_address` |
| Pending approvals | `GET /guard/hitl` | list of HITL requests |
| Approve / deny | `POST /guard/hitl/{id}/decide` | `{approve, decided_by, note}` — **needs biometric gate in front** |
| Approve + execute (money) | `POST /policy/hitl/{id}/approve-and-execute` | the one that actually pays |
| Audit / order history | `GET /api/policy/audit`, `GET /guard/audit` | `AuditEntry{actor, action, subject, reason, details}` |
| Orders | `GET /api/store/orders/{order_id}` | per order |
| Payment history | `GET /payment/history` | settled payments |
| Cards | `GET /payment/cards`, `POST /payment/cards` | `RegisterCardRequest{rec_id, card_mask, expiry, holder, flitt_rectoken}` — mask only |
| Biometrics | `POST /api/channels/telegram/verify` | existing `BiometricManager` Mini App flow |
| Voice transcripts | `POST /api/voice/stt` returns `{text, provider, model}` | transcript persistence is **new** (§6) |

**Gap:** no transcript store exists. Everything else is wiring, not building.

## 4. Daughter's UI map

```
/start (principal)
├── 💰 ლიმიტები            → limits screen (§4.1)
├── 🚫 აკრძალული კატეგორიები → category toggles (§4.2)
├── 🏪 მაღაზიები            → merchant toggles (§4.3)
├── 📋 შეკვეთების ისტორია    → order history (§4.4)
├── 📝 საუბრების ჩანაწერები  → transcripts (§4.5)
├── 💳 ბარათი               → card management (§4.6)
└── 🟡 დასადასტურებელი        → pending approvals with biometrics (§4.7)
```

### 4.1 Limits

Inline-keyboard editor, one value per row, `−`/`+` and a "custom" prompt:

```
დღიური ლიმიტი:        60 ₾   [−5] [+5] [შეცვლა]
ავტომატური ლიმიტი:    40 ₾   [−5] [+5] [შეცვლა]   ← above this: biometric approval
დღეში შეკვეთები:       2      [−1] [+1]
დაბრუნების ლიმიტი:    25 ₾   [−5] [+5]
```

Writes `POST /guard/mandates` with the changed field only. Confirmation message
echoes old → new. Hard ceilings from env (`HARD_CAP_GEL`) are enforced by
`guard`; the bot must surface the rejection reason in Georgian, not swallow it.

### 4.2 Blocked categories

Toggle list rendered from `categories_blocked` + `categories_allowed`:

```
✅ რძის პროდუქტები    ❌ ალკოჰოლი
✅ პური              ❌ თამბაქო
✅ ხილი               ❌ სასაჩუქრე ბარათი
```

Tapping toggles. **Alcohol/tobacco removal from the blocked list requires
biometric confirmation** — that is the highest-risk setting in the product.

### 4.3 Preferred shops

Same toggle pattern over `merchants_allowed`. Shows live availability from
`merchant` (Wolt venues + local catalog) so she ticks shops that actually
deliver to the saved address. At least one must stay selected.

### 4.4 Order history

Paginated list (5 per page) from `GET /api/policy/audit` filtered to
`action in (pay, refund)` and `GET /payment/history`, joined on order id:

```
#A1B2 · 12 დეკ · Carrefour · 38.40 ₾ · ✅ გადახდილი
   რძე ×2, პური ×1            [დეტალები] [ქვითარი]
```

`დეტალები` shows items, policy decision, and the audit trail for that order.

### 4.5 Call transcripts

Per-session list (parent's voice/text turns), newest first:

```
12 დეკ 14:03 · 6 შეტყობინება · ✅ დადასტურდა   [გახსნა]
```

Opening shows the parent's turns + agent replies + the policy decision, with
PII redacted (card masks kept, addresses partially masked). **Read-only** —
no reply-from-here in v1.

### 4.6 Card management

```
💳 Visa ····8812   12/28   მოქმედებს     [წაშლა]
+ ბარათის დამატება
```

"Add card" opens a `WebApp` Mini App (not a chat message) so card entry happens
in a controlled form, then registers via `POST /payment/cards` with the
provider token + mask. The bot confirms with the mask only. Never echoes a PAN.

### 4.7 Pending approvals (biometrics)

Push notification already exists (`notify_hitl_pending`). This adds the list
view and the gate:

```
🟡 38.40 ₾ · Carrefour · 2 პროდუქტი
   მიზეზი: ავტომატურ ლიმიტზე მაღალია
   [👆 თითის ანაბეჭდით დადასტურება]   [❌ უარი]
```

Flow: button → `WebAppInfo` Mini App → `BiometricManager` → `POST
/api/channels/telegram/verify` → on success `POST
/policy/hitl/{id}/approve-and-execute`. Any failure path leaves the order
pending (never auto-approves).

## 5. Parent-side additions (small)

| Feature | Behaviour |
|---|---|
| `/orders` | parent sees **only their own** recent orders, read-only, no prices-by-shop breakdown |
| Order confirmation read-back | after payment, parent hears/sees the basket + total in Georgian |
| Limit-hit message | "ეს შეკვეთა ოჯახის დადასტურებას საჭიროებს" — no numbers about remaining budget |
| `/lang` | `ka` / `en` switch (bilingual requirement) |

## 6. New backend pieces required

| Piece | Where | Why |
|---|---|---|
| Transcript store | `app/voice/transcripts.py` + SQLite table `transcripts(id, session_id, role, text, at, language, redacted)` | nothing persists STT/agent turns today |
| Role resolution | `app/channels/telegram/roles.py` | principal vs parent from env allowlists |
| Card listing proxy | `app/payment/router.py` → `/api/payment/cards` (GET) | dev exposes `/payment/cards` on the standalone app; the monolith needs the contract route |
| Mandate update proxy | `app/policy/router.py` → `/api/policy/mandate` (GET/POST) | keeps the bot talking to `app/*` contracts only |

All four are thin adapters — no new business logic, no new deps.

## 7. Acceptance criteria

1. Principal sees the 7-item menu; parent sees a 3-item menu. Sending a
   principal callback as the parent is refused + audited.
2. Changing the daily limit persists and the parent's next order reflects it
   (one integration test).
3. Removing `alcohol` from blocked categories demands biometrics; refusing
   leaves the category blocked.
4. Order above `per_order_auto_limit_gel` creates a HITL; approval **without**
   biometrics is rejected; with biometrics it executes and the audit shows
   `actor=channel:telegram:principal`.
5. Order history paginates and joins payments correctly for 10 seeded orders.
6. Transcript view shows turns for a session and contains no PAN, no full
   address, no API key.
7. Card add/remove works through the Mini App path; the bot's confirmation
   message contains only the mask.
8. All Georgian strings have an English counterpart; `/lang` switches both the
   UI and the agent's reply language.

## 8. Out of scope (v1)

Multi-parent households, per-child mandates, scheduled limit changes
("weekends only"), spending analytics charts, exports, and any card form inside
the chat itself.
