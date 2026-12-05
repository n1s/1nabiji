# Repo split — client vs backend

> **Status: executed (option C).** The repo is now `backend/` + `contracts/` +
> `client/`, and worktrees were consolidated into a single checkout at
> `~/git/1nabiji`. This document is kept as the rationale and as the migration
> recipe for options A (two repos) and B (three repos) if they are ever needed.
> Statements below that say "today" describe the state *before* the split.

How to cut this monolith into repositories that can be worked on (and shipped)
independently, without breaking the invariants that make the demo safe.

**Verdict up front:** the code is *already* split along the right seam. The
`app/*` layer talks to the services over HTTP (`httpx` + ASGI transport), and
`guard/`, `merchant/`, `payment/`, `agent/`, `solana_rail/` never import
`app.*`. So this is a packaging exercise, not a rewrite.

```
guard/ merchant/ payment/ agent/ solana_rail/     ← no `from app.*` anywhere ✓ (verified)
        ▲                    │
        │  HTTP (httpx)      │  in-process ASGI transport for tests
        │                    ▼
app/{store,policy,payment,agent}   thin facades over the above
        ▲
        │  imports app.contracts (17 pydantic models)
        │
app/{voice,channels,ui} + app/main.py              ← the "client" surface
```

## 1. What actually splits, and where

| Boundary | Belongs to | Why |
|---|---|---|
| `app/contracts/schemas.py` | **shared** | the only real coupling between the two sides (17 models) |
| `guard/`, `merchant/`, `payment/`, `agent/`, `solana_rail/` | **backend** | security + money + LLM; never ships to a client |
| `app/{store,policy,payment,agent}` facades | **backend** | they are HTTP wrappers over backend services |
| `app/voice/` (providers, router) | **backend** | holds `ELEVENLABS_API_KEY`, `OPENAI_API_KEY` |
| `app/channels/telegram/bot.py`, `router.py` | **backend** | holds `BOT_TOKEN`, runs the webhook |
| `app/channels/telegram/{handlers,fsm,roles}.py` | **backend** (logic) | role checks + mandate writes must be server-side |
| `app/channels/telegram/static/*` (Mini Apps) | **client** | biometric/card forms; no secrets |
| `app/ui/*.html`, `app/ui/static/*` | **client** | chat + approve + mic loop |
| `agent/planner.py` LLM calls | **backend** | API keys, quarantine logic |

**Rule of thumb:** if it holds a secret or enforces a limit, it is backend. If
it renders a screen or captures a fingerprint, it is client.

## 2. Three viable splits

### Option A — two repos, one deployable backend (recommended)

```
1nabiji-backend/          (private)
├── guard/ merchant/ payment/ agent/ solana_rail/
├── app/                  (all facades + channels + voice + main.py)
├── contracts/            ← extracted package, vendored into both
└── Dockerfile, pyproject.toml

1nabiji-client/           (public-safe)
├── chat/                 chat.html + voice.js
├── approve/              approve.html
├── mini-apps/            biometry + card forms (Telegram WebApp)
└── package.json          build → static bundle uploaded to backend /static
```

Client is pure static assets + a `CONTRACT_VERSION` file. Backend serves them
or a CDN does. **No secrets, no limits, no policy logic in the client** — so it
can be public and still safe.

### Option B — three repos (service-per-repo)

```
1nabiji-contracts/   pydantic models + OpenAPI, published to a private index
1nabiji-core/        guard + merchant + payment + agent + solana_rail (ports 8003-8006)
1nabiji-edge/        app/* facades + channels + voice + main.py (port 8000)
```

Worth it only when the core services get their own deploy cadence (they are
already standalone FastAPI apps with health endpoints and fixed ports — the
seam exists). Cost: versioning three artifacts, a private package index, and
compose wiring.

### Option C — keep the monorepo, split by workspace

```
1nabiji/
├── backend/    ← move guard/ merchant/ payment/ agent/ app/ here
├── client/     ← move app/ui + channels/static here
└── contracts/  ← app/contracts/schemas.py
```

No repo split, but the boundary becomes physical and CI can lint it
(`import-linter`: `client` must not import `backend`). **Lowest cost, keeps the
hackathon velocity** — this is what I would do *today* and revisit after the
demo.

## 3. The contract is the API — make it explicit

Before the split, `app/contracts/schemas.py` was imported directly by `app/policy`
and `app/store` (now `contracts/app_contracts/schemas.py`). Across repos that becomes a real dependency, so:

1. Extract it to `contracts/` (a plain package, no FastAPI imports).
2. Publish the **OpenAPI** the facades already generate (`/openapi.json` from
   `backend/app/main.py`) as the client's source of truth.
3. Add `CONTRACT_VERSION` (semver). Client declares which it targets; the
   backend rejects a mismatch at `/api/version` with a clear error.
4. Generate the client's TypeScript types from that OpenAPI
   (`openapi-typescript`) so the Telegram Mini Apps stop hand-writing payloads.

## 4. What must NOT move to the client, ever

- Mandate signing keys (`guard/keys/`), `MANDATE_SIGNING_SECRET`
- `BOT_TOKEN`, `ELEVENLABS_API_KEY`, `OPENAI_API_KEY`, Flitt/TBC secrets
- Limit enforcement, category blocking, HITL decisions, biometric *verification*
  (the Mini App collects the fingerprint assertion; **the server verifies it**)
- Card PAN/CVV — the Mini App posts to the provider form; the backend stores a
  mask + `flitt_rectoken` only

`BiometricManager` in Telegram produces a signed assertion bound to the bot
token — treat it like a credential and verify server-side
(`verify_telegram_init_data`, already implemented in `bot.py`).

## 5. Migration path (in order, each step shippable)

1. **Move files, keep one repo** (Option C). Add `import-linter` rules:
   `client → backend` forbidden; `backend → client` forbidden; both may import
   `contracts`.
2. **Extract `contracts/`** as its own directory + package. Point `app/*` at it.
3. **Split the client repo** (Option A): static assets + OpenAPI-generated
   types. Backend serves the built bundle; add `CONTRACT_VERSION` handshake.
4. **Only if deploy cadence demands it**, split core services (Option B) —
   they already run standalone on 8003–8006 with `/health`.

## 6. Test implications

| Repo | Tests |
|---|---|
| backend | current 38 (`tests`, `merchant/tests`, `guard/tests`, `payment/tests`) |
| client | contract tests only: OpenAPI schema diff, Mini App payload validation against generated types, no-secret lint (`grep` for `sk_`, `BOT_TOKEN`) |
| both | a single `contracts` test job that fails if the published version drifts |

## 7. Concrete first commit (when we do it)

```
git mv app/ui client/ui
git mv app/channels/telegram/static client/mini-apps
git mv app/contracts contracts
mkdir -p backend && git mv guard merchant payment agent solana_rail app backend/
# fix imports, add import-linter, CI, CONTRACT_VERSION
```

Everything is `git mv` — no file content changes on the first pass, so review is
purely structural and a revert is one commit.
