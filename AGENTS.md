# AGENTS.md — start here

You are working on **1nabiji** — a mandate-guarded voice grocery agent for
Georgian seniors (GAIA 2026 hackathon, agentic payments track). Read this file
fully before writing any code. It tells you what exists, what the rules are,
and which knowledge repo to load for every subsystem.

## Project in one paragraph

An elderly parent talks to an AI agent in Georgian; the agent shops a scraped
1nabiji catalog, builds a cart, and **cannot pay**. It submits a payment intent
to an independent Policy Service, which checks a family-signed mandate
(AP2-style), screens for prompt injection, recomputes totals from the DB, and
then auto-approves, escalates to the family member's `/approve` page, or blocks.
Approved intents are paid via a sandbox payment adapter (TBC / Flitt / mock).
Everything lands in an append-only audit log.

## Authoritative docs (read before touching anything)

| Doc | Read when |
|---|---|
| [`PRD.md`](PRD.md) | **First, always.** Module contracts, hard constraints, acceptance criteria. The spec is normative — where this file and the PRD disagree, the PRD wins. |
| [`README.md`](README.md) | Architecture diagram, demo scenarios, what's real vs mock. |
| [`DATA.md`](DATA.md) | **Before touching `app/store` or anything catalog-related.** Schema, loading, quirks of the shipped data, provenance. |

## Knowledge repo: `~/git/gaia`

A second repo on this machine holds vendored docs and skills for every
subsystem. **Read from there instead of guessing APIs or crawling the web.**

| You are working on... | Load |
|---|---|
| Payments (TBC / Flitt sandbox) | `~/git/gaia/.agents/skills/tbc-bank-api/SKILL.md`, `~/git/gaia/.agents/skills/bank-of-georgia-api/SKILL.md`, `~/git/gaia/.agents/skills/flitt-integration-skill/SKILL.md` — then only the references their routing tables name. **No invented endpoints/fields/signatures.** Flitt sandbox credentials live in `.env.example` (public test values, no registration). |
| Mandates / AP2 / agent commerce | `~/git/gaia/docs/ucp/` (spec; AP2 mandates: `specification/payment/extensions/ap2-mandates.md`) |
| Voice — Georgian STT/TTS | `~/git/gaia/docs/elevenlabs.md` + `~/git/gaia/docs/elevenlabs/`. **Georgian requires model `eleven_v4` / `eleven_v4_turbo` / `eleven_v3*`** — `eleven_turbo_v2_5` in `.env.example` does NOT cover `ka` |
| FastAPI / backend | `~/git/gaia/docs/fastapi/` — `README.md` first (routing table), `reference/` for API lookup |
| API request/response shapes | `app/contracts/schemas.py` — pydantic models, the single source of truth. Channels and modules reuse these; never define private duplicates. |
| UCP store tools (MCP) | `~/git/gaia/docs/ucp/specification/shopping/` — cart/checkout MCP bindings; `~/git/gaia/docs/ucp/IMPLEMENTATION.md` for SDKs |

## Hard rules (from PRD §2 — non-negotiable)

1. `app/agent` **must never import or call** `app/payment`. All payment goes
   through `policy.evaluate_and_execute(intent)`. If your change lets the agent
   reach payment, the change is wrong.
2. Sandbox only. No real money, cards, or production bank keys. Placeholders in
   generated code: `FLITT_MERCHANT_ID`, `PAYMENT_SANDBOX_KEY`, `MANDATE_SIGNING_SECRET`.
3. Every decision (allow / escalate / block / pay / refund) is written to the
   append-only `audit_logs` table with its reason.
4. Cart totals are **recomputed from the store DB** in policy — never trust the
   agent's claimed total.
5. Python 3.11+, FastAPI, SQLite, plain HTML/JS for `/chat` and `/approve`.
   No heavy build tools, no new heavy deps without saying why.
6. `.env` is git-ignored. Never print, log, or commit secrets.

## State of the repo

Scaffold + API contract: `app/{store,policy,payment,agent,ui,voice,channels/telegram,contracts}`
exist; `app/contracts/schemas.py` is the agreed API surface. Check `git log`
for implementation progress. **Catalog data has landed:**
`data/seed/catalog.sqlite` (1 442 products) + `data/raw/*.json` — read
[`DATA.md`](DATA.md) before wiring up `app/store`. Current phase: implement
PRD §4 modules A–E to pass §5 acceptance criteria. Channels (Telegram, voice)
call core functions through the contract — never SQLite directly.

## Conventions

- Georgian user-facing strings live in the agent's prompts / UI copy; keep them
  in one place per module, not scattered.
- Each module gets its own router (`APIRouter`), mounted in `app/main.py`.
- Tests: `tests/unit` for contracts, `tests/redteam` for the 5 attack scenarios
  in README §5. Both must pass before any payment code is called done.
- Demo products with injected prompt text are planted by us and marked as such
  in the seed data.

## Session hygiene

- This repo has Entire enabled — checkpoints happen automatically, `git commit`
  after every coherent chunk of work.
- Before finishing, re-read PRD §5 acceptance criteria and check off what now
  passes. Report honestly what doesn't.
