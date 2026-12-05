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

Multiple worktrees exist on this machine and more than one agent may be active.
**Read [`docs/branches.md`](docs/branches.md) before creating a branch or
touching a shared path.** Summary:

- `origin/dev` is the product; `master` is a frozen scaffold — never commit
  feature work to `master`.
- Active integration branch: `telegram-shopping` in `~/git/1nabiji-dev`.
- Superseded branches (`voice`, `telegram` off `master`): reference only, port
  files individually, never merge.
- One branch per worktree; disjoint file ownership (table in that doc).

## 2. Current Architecture & Implementation Status

### Implemented & Verified (`94/94` pytest passing)

| Service / Module | Directory | Port / Route | UI | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **Unified Monolith & Contract Facades** | `app/` (`store`, `policy`, `payment`, `agent`, `voice`, `channels/telegram`) | `8000` (single process) | `/`, `/chat`, `/approve`, `/api/channels/telegram/biometry` | Modular monolith ([`app/main.py`](app/main.py)) exposing thin contract facades over `merchant/`, `guard/`, `payment/`, `agent/` bound to [`app/contracts/schemas.py`](app/contracts/schemas.py). |
| **Merchant (MCP + UCP + x402 V2)** | `merchant/` (`app/store/`) | `8003` (or `/wolt`, `/ucp`, `/mcp`, `/api/store/*`) | `/ui` (`/store/ui`) | Live Wolt Tbilisi search + local `cache.json` fallback + merged 2Nabiji catalog (`1,444+` items), `{en, ka}` translations, UCP compare/cart/checkout/delivery, **x402 V2** (`HTTP 402` + `PAYMENT-REQUIRED` → 5-step Devnet RPC Verifier → `HTTP 200` + `PAYMENT-RESPONSE`), MCP JSON-RPC 2.0, malicious promo trap store. |
| **Agent Guard & Policy** | `guard/` (`app/policy/`) | `8004` (or `/guard`, `/policy`, `/api/policy/*`) | `/ui` (`/policy/ui`) | Independent security boundary: Ed25519 AP2 Mandates, `VoiceIntentProof`, authoritative Merchant cart re-verification (`cart_hash`), live NBG GEL/USD FX (`300s` TTL), OpenAI-SDK Guard LLM + deterministic regex floor, HITL gate (`> 40 GEL`), refund blast-radius (`<= 25 GEL`), Solana Emergency Freeze enforcement, append-only SHA-256 hash-chain audit DB. |
| **Payment Rail 1 & 2 (Flitt + TBC + Solana x402)** | `payment/` (`app/payment/`) | `8005` (or `/payment`, `/api/payment/callback`) | `/ui` (`/payment/ui`) | Zero-bypass token enforcement (`HTTP 403` without valid Guard Ed25519 token), `idempotency_key` anti-double-charge, **live Flitt GEL Gateway**, live TBC OAuth + commercial FX, bank rejection recovery, **x402 V2 Solana Devnet client** (`402` → `TransferChecked + SPL Memo` → `200` + Escrow refunds via injected executor), delegate-only Solana view (zero owner key access). |
| **Solana Devnet Rail (Stages 9–11)** | `solana_rail/` | `/solana/*` | `/approve`, `/chat` | Key-separated daughter USDC wallet (`FamilyOwnerWallet` isolated from `PaymentDelegateView`), Devnet RPC client (`confirmed`), live GEL/USDC balance at NBG FX, `SPL Token Approve` + auto SOL gas topup, **Emergency Freeze (`SPL Token Revoke`)**, **x402 V2 Verifier**, and **Native 2-of-3 SPL Multisig Escrow** (`Child + Guard + Merchant`: `Guard+Merchant` Delivery Settlement → Merchant ATA, `Child+Guard` Dispute Refund → Daughter ATA, `1-of-3` rejected). |
| **Stage 5 Agent (LangGraph Dual-LLM + Vision)** | `agent/` (`app/agent/`) | `8006` (or `/agent`, `/api/agent/*`) | `/chat` | **LangGraph** `StateGraph` (`fetch_and_quarantine` → `planner_reason` → `policy_submit`), rail switcher (`solana_x402_escrow` / `tbc_sandbox_gel`), live 5-step x402 trace & Explorer links, MCP JSON-RPC 2.0 store calls, Georgian price comparison, isolated **Vision LLM** (`qwen/qwen3.8-27b`) inspecting uploaded or courier `proof_of_delivery` photos. |
| **Voice Gateway** | `app/voice/` | `/api/voice/*` | `/chat` mic | Unified Georgian STT/TTS: Groq Whisper (`whisper-large-v3-turbo`) + ElevenLabs (`eleven_v4` for `ka`) with browser Web Speech fallback. |
| **Telegram Biometry HITL Channel** | `app/channels/telegram/` | `/api/channels/telegram/*` (or standalone) | `/api/channels/telegram/biometry` | `aiogram 3` + auto `cloudflared` tunnel + `Telegram.WebApp.BiometricManager` (`Bot API 7.2+`) wired directly to `PolicyOrchestrator.approve_hitl_and_execute`. |

### Remaining Roadmap Stages
All core & Solana stages (Stages 1–11) implemented and verified.

---

## 3. Hard Security & Design Invariants (NEVER VIOLATE)

1. **Zero-Bypass Payment Rule:** `payment/` MUST reject (`HTTP 403`) any payment or refund missing a valid, unexpired, unconsumed Ed25519 token signed by `guard/`. Never add a convenience endpoint or UI shortcut that skips Guard verification.
2. **Agent Zero-Payment & Zero-Key Invariant:** Neither `agent/` nor `app/agent/` may EVER import `payment` or `app.payment`, or store private keys (`Ed25519`, Flitt, TBC). Enforced in both `tests/test_stage5_and_monolith.py` and `tests/unit/test_contracts_and_facades.py`.
3. **Deterministic Safety Floor:** Even when Guard LLM is configured, deterministic rules (`guard/firewall.py` + `guard/llm_guard.py`) unconditionally enforce daily limits, per-order HITL threshold (`> 40 GEL`), refund cap (`<= 25 GEL`), blocked merchants/categories, price/FX tamper detection, and regex injection patterns.
4. **Server-Side Pricing & Hash Authority:** `guard/` MUST fetch canonical cart totals and `cart_hash` directly from `merchant/` (`GET /ucp/carts/{cart_id}`), never trusting agent-claimed prices or FX rates.
5. **Idempotency & Anti-Double-Charge:** All `pay` and `refund` operations require `idempotency_key` backed by `UNIQUE` constraints in SQLite (`payment/storage.py`). Failed payments must only be retried via `/payment/recover/{pay_id}` with a *new* `idempotency_key`; `Succeeded` payments must never be re-charged.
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

### Run Full Test Suite (`94/94` passing — Unit Contracts + Red-Team + Microservices + Stage 5 + Solana Stages 9–11 + client GUI + security)
```powershell
python -m pytest merchant/tests guard/tests payment/tests tests -v
```

### Launch Unified Modular Monolith (Recommended Single Command)
```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# or: python scripts/run_monolith.py --port 8000
```
- Parent Shopping + Vision Refund UI: `http://127.0.0.1:8000/chat`
- Family HITL Approval + Mandates + Audit UI: `http://127.0.0.1:8000/approve`
- Telegram Fingerprint Mini App: `http://127.0.0.1:8000/api/channels/telegram/biometry`
- Service Consoles: `http://127.0.0.1:8000/store/ui`, `/policy/ui`, `/payment/ui`, `/docs`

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

- `app/`
  - `app/main.py` — Unified FastAPI modular monolith mounting all domain engines & `app/*` contract facades
  - `app/contracts/schemas.py` — Single source of truth Pydantic contracts shared by all channels
  - `app/store/` — Store contract adapter (`/api/store/*`) wrapping `merchant/`
  - `app/policy/` — `PolicyOrchestrator` + contract router (`/api/policy/*`) bridging `guard/` → `app.payment`
  - `app/payment/` — `PaymentProvider` adapter (`/api/payment/callback`) wrapping `payment/`
  - `app/agent/` — Facade (`/api/agent/*`) wrapping `agent/` (zero payment access)
  - `app/voice/` — Unified Groq Whisper + ElevenLabs `eleven_v4` STT/TTS gateway (`/api/voice/*`)
  - `app/channels/telegram/` — Migrated `aiogram 3` + `BiometricManager` Mini App + `cloudflared` tunnel wired to HITL approvals
  - `app/ui/chat.html` & `app/ui/approve.html` — Parent & Family Web UIs
- `agent/`, `merchant/`, `guard/`, `payment/` — Core Stage 1–5 services (also runnable standalone on `:8003–:8006`)
- `tests/`
  - `tests/unit/test_contracts_and_facades.py` — Contract & facade unit tests
  - `tests/redteam/test_redteam_suite.py` — All PRD/README red-team attack scenarios
  - `tests/test_stage5_and_monolith.py` — LangGraph Dual-LLM, MCP, 1-line model switcher, and Vision `proof_of_delivery` tests
- `docs/architecture.md` & `scripts/run_monolith.py` — Architecture overview & monolith launch helper
