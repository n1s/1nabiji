# AGENTS.md — 1nabiji AI Agent Guide

> **Operational guide for AI coding agents and engineers working on `1nabiji` (`1nabiji`).**
> Authoritative specs: [`PRD.md`](PRD.md) (module contracts, hard constraints, §5 acceptance criteria) and [`README.md`](README.md) (architecture & demo scenarios). Every file path, command, port, and test count below is verified against the current repository state.

---

## 1. Project Overview

**1nabiji** is a mandate-guarded Georgian grocery ordering, family remittance, and defect-refund platform built for the **GAIA National AI Hackathon 2026 (+ Solana Track)**:
- An elderly parent in Tbilisi shops in Georgian (or Russian/English) via voice/chat across local catalogs (**Wolt** + **2Nabiji** `1,444+` items, Carrefour, Goodwill, Agrohub).
- The shopping agent **cannot pay** and **never imports or calls `payment` or `app.payment`**. It submits intents to an independent **Policy / Guard** layer (`policy.evaluate_and_execute` / `/api/policy/evaluate`), which enforces family-signed **AP2 Mandates** (Ed25519), live NBG GEL/USD FX, canonical Merchant cart verification (`cart_hash`), Dual-LLM Quarantine in **LangGraph** + Guard LLM prompt-injection firewall, HITL family approval (`/approve` or Telegram `BiometricManager`), and blast-radius refund limits.
- **Payment** executes settled GEL transactions via **Live Georgian Flitt Gateway** (`pay.flitt.com`, sandbox merchant `1549901` / `test`) + **TBC Developer Portal** (`TBC OAuth` + commercial FX), with Solana Devnet x402 planned in Stage 7.

---

## 1a. Branch & Worktree Policy

**One repo, one worktree** (`~/git/1nabiji`). Read
[`docs/branches.md`](docs/branches.md) before branching. Summary:

- **`origin/master` is the product and the deploy branch** (`scripts/deploy.sh`
  ships it).
- `dev` is frozen at the same commit — do not push new work there; branch from
  `origin/master` instead.
- Short-lived topic branches, merged into `master` with `--no-ff`.
- `client/` holds no secrets and no business rules; `backend/{guard,merchant,...}`
  are upstream services — treat as read-only unless the change is yours.

## 2. Current Architecture & Implementation Status

### Implemented & Verified (`110` pytest passing)

| Service / Module | Directory | Port / Route | UI | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **Unified Monolith & Contract Facades** | `app/` (`store`, `policy`, `payment`, `agent`, `voice`, `channels/telegram`) | `8000` (single process) | `/` (client GUI) · `/family` · `/login` · `/chat` `/approve` (legacy rich pages) · `/api/channels/telegram/biometry` · `/dev` (console index) | Modular monolith ([`backend/app/main.py`](backend/app/main.py)) exposing thin contract facades over the services, bound to [`contracts/app_contracts/schemas.py`](contracts/app_contracts/schemas.py). |
| **Merchant (MCP + UCP + x402 V2)** | `backend/merchant/` (`backend/app/store/`) | `8003` (or `/wolt`, `/ucp`, `/mcp`, `/api/store/*`) | `/ui` (`/store/ui`) | Live Wolt Tbilisi search + local `cache.json` fallback + merged 2Nabiji catalog (`1,444+` items), `{en, ka}` translations, UCP compare/cart/checkout/delivery, **x402 V2** (`HTTP 402` + `PAYMENT-REQUIRED` → 5-step Devnet RPC Verifier → `HTTP 200` + `PAYMENT-RESPONSE`), MCP JSON-RPC 2.0, malicious promo trap store. |
| **Agent Guard & Policy** | `backend/guard/` (`backend/app/policy/`) | `8004` (or `/guard`, `/policy`, `/api/policy/*`) | `/ui` (`/policy/ui`) | Independent security boundary: Ed25519 AP2 Mandates, `VoiceIntentProof`, authoritative Merchant cart re-verification (`cart_hash`), live NBG GEL/USD FX (`300s` TTL), OpenAI-SDK Guard LLM + deterministic regex floor, HITL gate (`> 40 GEL`), refund blast-radius (`<= 25 GEL`), Solana Emergency Freeze enforcement, append-only SHA-256 hash-chain audit DB. |
| **Payment Rail 1 & 2 (Flitt + TBC + Solana x402)** | `backend/payment/` (`backend/app/payment/`) | `8005` (or `/payment`, `/api/payment/callback`) | `/ui` (`/payment/ui`) | Zero-bypass token enforcement (`HTTP 403` without valid Guard Ed25519 token), `idempotency_key` anti-double-charge, **live Flitt GEL Gateway**, live TBC OAuth + commercial FX, bank rejection recovery, **x402 V2 Solana Devnet client** (`402` → `TransferChecked + SPL Memo` → `200` + Escrow refunds via injected executor), delegate-only Solana view (zero owner key access). |
| **Solana Devnet Rail (Stages 9–11)** | `backend/solana_rail/` | `/solana/*` | `/approve`, `/chat` | Key-separated daughter USDC wallet (`FamilyOwnerWallet` isolated from `PaymentDelegateView`), Devnet RPC client (`confirmed`), live GEL/USDC balance at NBG FX, `SPL Token Approve` + auto SOL gas topup, **Emergency Freeze (`SPL Token Revoke`)**, **x402 V2 Verifier**, and **Native 2-of-3 SPL Multisig Escrow** (`Child + Guard + Merchant`: `Guard+Merchant` Delivery Settlement → Merchant ATA, `Child+Guard` Dispute Refund → Daughter ATA, `1-of-3` rejected). |
| **Stage 5 Agent (LangGraph Dual-LLM + Vision)** | `backend/agent/` (`backend/app/agent/`) | `8006` (or `/agent`, `/api/agent/*`) | `/chat` | **LangGraph** `StateGraph` (`fetch_and_quarantine` → `planner_reason` → `policy_submit`), rail switcher (`solana_x402_escrow` / `tbc_sandbox_gel`), live 5-step x402 trace & Explorer links, MCP JSON-RPC 2.0 store calls, Georgian price comparison, isolated **Vision LLM** (`qwen/qwen3.8-27b`) inspecting uploaded or courier `proof_of_delivery` photos. |
| **Voice Gateway** | `backend/app/voice/` | `/api/voice/*` | `/chat` mic | Unified Georgian STT/TTS: Groq Whisper (`whisper-large-v3-turbo`) + ElevenLabs (`eleven_v4` for `ka`) with browser Web Speech fallback. |
| **Telegram Biometry HITL Channel** | `backend/app/channels/telegram/` | `/api/channels/telegram/*` (or standalone) | `/api/channels/telegram/biometry` | `aiogram 3` + auto `cloudflared` tunnel + `Telegram.WebApp.BiometricManager` (`Bot API 7.2+`) wired directly to `PolicyOrchestrator.approve_hitl_and_execute`. |

### Remaining Roadmap Stages
All core & Solana stages (Stages 1–11) implemented and verified.

---

## 3. Hard Security & Design Invariants (NEVER VIOLATE)

1. **Zero-Bypass Payment Rule:** `payment/` MUST reject (`HTTP 403`) any payment or refund missing a valid, unexpired, unconsumed Ed25519 token signed by `guard/`. Never add a convenience endpoint or UI shortcut that skips Guard verification.
2. **Agent Zero-Payment & Zero-Key Invariant:** Neither `backend/agent/` nor `backend/app/agent/` may EVER import `payment` or `backend/app/payment`, or store private keys (`Ed25519`, Flitt, TBC). Enforced in both `tests/test_stage5_and_monolith.py` and `tests/unit/test_contracts_and_facades.py`.
3. **Deterministic Safety Floor:** Even when Guard LLM is configured, deterministic rules (`backend/guard/firewall.py` + `backend/guard/llm_guard.py`) unconditionally enforce daily limits, per-order HITL threshold (`> 40 GEL`), refund cap (`<= 25 GEL`), blocked merchants/categories, price/FX tamper detection, and regex injection patterns.
4. **Server-Side Pricing & Hash Authority:** `guard/` MUST fetch canonical cart totals and `cart_hash` directly from `backend/merchant/` (`GET /ucp/carts/{cart_id}`), never trusting agent-claimed prices or FX rates.
5. **Idempotency & Anti-Double-Charge:** All `pay` and `refund` operations require `idempotency_key` backed by `UNIQUE` constraints in SQLite (`backend/payment/storage.py`). Failed payments must only be retried via `/payment/recover/{pay_id}` with a *new* `idempotency_key`; `Succeeded` payments must never be re-charged.
6. **Dual-LLM Isolation (Stage 5 rule):** Never pass raw Wolt/merchant `description` text into the tool-calling Planner LLM context; sanitize through `QuarantineExtractor` in the LangGraph `fetch_and_quarantine` node first.
7. **Clean Socket Lifecycles:** External `AsyncOpenAI` / `aiohttp` / `httpx` clients used inside FastAPI routes must be properly closed (`async with ...`) so `TestClient` and Windows event loops exit cleanly.
8. **Secrets Hygiene:** NEVER hardcode API keys, tokens, or `.env` values in code, tests, docs, or commits. Ignored paths in `.gitignore`:
   - `.env`, `**/.env`, `.venv/`, `.idea/`, `.pytest_cache/`, `__pycache__/`, `*.pyc`
   - `cloudflared.exe`, `guard/audit_guard.db*`, `guard/keys/`, `payment/payment_tbc.db*`, `merchant/static/thumbs/`, `solana_rail/keys*/`, `solana_rail/state.json`

---

## 4. Local Environment & Tooling Quirks (Windows)

- **Workspace Root:** `D:\PycharmProject\DuckTape`
- **Virtualenv Python:** `D:\PycharmProject\DuckTape\.venv\Scripts\python.exe` (Python 3.13)
- **No `git.exe` installed:** Standard `git` CLI is not installed on this machine. Use pure-Python **`dulwich`** inside `.venv` for git status, staging, commits, and pushes:
  ```powershell
  python -c "from dulwich import porcelain; print(porcelain.status('.'))"
  ```
- **Single Root `.env`:** All backend + LLM + Payment + Telegram (`BOT_TOKEN`, `WEBAPP_URL`, `TELEGRAM_FAMILY_CHAT_ID`) env vars live in root `.env` (see `.env.example`).

---

## 5. Quick Start & Test Commands

Run from `D:\PycharmProject\DuckTape` with `(.venv)` activated:

### Run Full Test Suite (`110` passing — Unit Contracts + Red-Team + Microservices + Stage 5 + Solana Stages 9–11 + client GUI + security)
```powershell
python -m pytest tests backend/merchant/tests backend/guard/tests backend/payment/tests -v
```

### Launch Unified Modular Monolith (Recommended Single Command)
```powershell
PYTHONPATH=backend:contracts python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# or: python scripts/run_monolith.py --port 8000
```
- Client GUI (parent chat): `http://127.0.0.1:8000/`
- Family dashboard (limits, categories, shops, orders, approvals, card): `/family`
- Password page (when `FRONT_PASS` is set): `/login`
- Legacy rich pages: `/chat` (vision refund, STT controls), `/approve`
- Telegram biometric approval sheet: `/api/channels/telegram/biometry`
- Developer console index + service consoles: `/dev`, `/store/ui`, `/policy/ui`, `/payment/ui`, `/docs`

### Standalone Telegram Biometry Bot + Auto Cloudflared Tunnel
```powershell
python -m app.channels.telegram
```

### 1-Line Switch Between Cloud & Local Qwen3 27B
```powershell
# Or set LLM_PROFILE=local_qwen3 in .env
Invoke-RestMethod -Method Post http://127.0.0.1:8000/agent/llm/config -ContentType "application/json" -Body '{"profile":"local_qwen3"}'
```

---

## 6. Key File Map

The repository is split into three trees (see [`docs/repo-split.md`](docs/repo-split.md)):

- `backend/` — all services and the monolith
  - `backend/app/main.py` — unified FastAPI monolith mounting every domain engine
  - `backend/app/{store,policy,payment,agent}/` — thin contract facades over the
    standalone services (`/api/store/*`, `/api/policy/*`, `/api/payment/*`, `/api/agent/*`)
  - `backend/app/voice/` — Groq Whisper + ElevenLabs STT/TTS gateway (`/api/voice/*`)
  - `backend/app/channels/telegram/` — aiogram 3 BiometricManager Mini App + HITL
  - `backend/app/security.py` — access guard (password login + rate limit)
  - `backend/guard/` — Agent Firewall + AP2 mandates (port 8004)
  - `backend/merchant/` — Wolt + 2Nabiji catalog, UCP, MCP, x402 (port 8003)
  - `backend/payment/` — Flitt + TBC rail (port 8005)
  - `backend/agent/` — LangGraph Dual-LLM planner + Vision (port 8006)
  - `backend/solana_rail/` — Devnet USDC rail, x402, 2-of-3 multisig escrow
- `contracts/` — `app_contracts/schemas.py`, the single source of truth for API models
- `client/` — static only, no secrets: `ui/` (chat, family dashboard, login) and
  `mini-apps/telegram/` (BiometricManager WebApp)

Tests: `tests/` (unit + redteam + stage suites), `backend/{guard,merchant,payment}/tests/`.

