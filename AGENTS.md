# AGENTS.md — 1nabiji / ZariCart AI Agent Guide

> **Operational guide for AI coding agents and engineers working on `1nabiji` (`ZariCart`).**
> Authoritative specs: [`PRD.md`](PRD.md) (module contracts, hard constraints, §5 acceptance criteria) and [`README.md`](README.md) (architecture & demo scenarios). Every file path, command, port, and test count below is verified against the current repository state.

---

## 1. Project Overview

**1nabiji / ZariCart** is a mandate-guarded Georgian grocery ordering, family remittance, and defect-refund platform built for the **GAIA National AI Hackathon 2026 (+ Solana Track)**:
- An elderly parent in Tbilisi shops in Georgian (or Russian/English) via voice/chat across local catalogs (**Wolt** + **2Nabiji** `1,444+` items, Carrefour, Goodwill, Agrohub).
- The shopping agent **cannot pay** and **never imports or calls `payment`**. It submits intents to an independent **Policy / Guard** layer (`policy.evaluate_and_execute`), which enforces family-signed **AP2 Mandates** (Ed25519), live NBG GEL/USD FX, canonical Merchant cart verification (`cart_hash`), Dual-LLM Quarantine + Guard LLM prompt-injection firewall, HITL family approval (`/approve`), and blast-radius refund limits.
- **Payment** executes settled GEL transactions via **Live Georgian Flitt Gateway** (`pay.flitt.com`, sandbox merchant `1549901` / `test`) + **TBC Developer Portal** (`TBC OAuth` + commercial FX), with Solana Devnet x402 planned in Stage 7.

---

## 2. Current Architecture & Implementation Status

### Implemented & Verified (`21/21` pytest passing)

| Service / Module | Directory | Port / Route | UI | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **Unified Monolith** | `app/` | `8000` (single process) | `/`, `/chat`, `/approve` | Modular monolith (`app/main.py`) bridging Store, Policy (`evaluate_and_execute`), Payment, Stage 5 Agent, shared [`app/contracts/schemas.py`](app/contracts/schemas.py), and Parent (`/chat`) + Family (`/approve`) UIs. |
| **Merchant (MCP + UCP)** | `merchant/` | `8003` (or `/wolt`, `/ucp`, `/mcp`) | `/ui` (`/store/ui`) | Live Wolt Tbilisi search + local `cache.json` fallback + merged 2Nabiji catalog (`1,444+` items), `{en, ka}` translations, UCP compare/cart/checkout/delivery, MCP JSON-RPC 2.0, malicious promo trap store. |
| **Agent Guard (Firewall)** | `guard/` | `8004` (or `/guard`, `/policy`) | `/ui` (`/policy/ui`) | Independent security boundary: Ed25519 AP2 Mandates, `VoiceIntentProof`, authoritative Merchant cart re-verification (`cart_hash`), live NBG GEL/USD FX (`300s` TTL), OpenAI-SDK Guard LLM + deterministic regex floor, HITL gate (`> 40 GEL`), refund blast-radius (`<= 25 GEL`), append-only SHA-256 hash-chain audit DB. |
| **Payment Rail 1 (Flitt + TBC)** | `payment/` | `8005` (or `/payment`) | `/ui` (`/payment/ui`) | Zero-bypass token enforcement (`HTTP 403` without valid Guard Ed25519 token), `idempotency_key` anti-double-charge, **live Flitt GEL Gateway** (`recurring` `rectoken`, hosted `checkout_url`, `status/order_id`, partial/full `reverse/order_id`), live TBC OAuth + commercial FX, bank rejection recovery (`/payment/recover/{pay_id}`), Merchant UCP checkout sync. |
| **Stage 5 Agent (Dual-LLM + Vision + STT)** | `agent/` | `8006` (or `/agent`) | `/chat` | **Quarantine LLM** sanitizes untrusted product descriptions; **Planner LLM** shops in Georgian/Russian/English with zero direct Payment access; **Vision LLM** (`qwen/qwen3.8-27b`) analyzes damaged-item photos; **Whisper STT** (`whisper-large-v3-turbo`) transcribes voice. |
| **Telegram Biometry** | `telrgram_biometry/` | `8000` (standalone) | `/` | Telegram Mini App (`aiogram 3` + FastAPI + auto `cloudflared` tunnel) verifying device fingerprint via `Telegram.WebApp.BiometricManager` (`Bot API 7.2+`). |

### Remaining Roadmap Stage
1. **Stage 7 (`solana/` Rail 2):** Real Solana Devnet x402 / USDC escrow rail consuming Guard `PaymentToken.amount_usdc` / `RefundToken.amount_usdc` (`payment_rail="solana_x402_escrow"`).

---

## 3. Hard Security & Design Invariants (NEVER VIOLATE)

1. **Zero-Bypass Payment Rule:** `payment/` MUST reject (`HTTP 403`) any payment or refund missing a valid, unexpired, unconsumed Ed25519 token signed by `guard/`. Never add a convenience endpoint or UI shortcut that skips Guard verification.
2. **Deterministic Safety Floor:** Even when Guard LLM is configured, deterministic rules (`guard/firewall.py` + `guard/llm_guard.py`) unconditionally enforce daily limits, per-order HITL threshold (`> 40 GEL`), refund cap (`<= 25 GEL`), blocked merchants/categories, price/FX tamper detection, and regex injection patterns.
3. **Server-Side Pricing & Hash Authority:** `guard/` MUST fetch canonical cart totals and `cart_hash` directly from `merchant/` (`GET /ucp/carts/{cart_id}`), never trusting agent-claimed prices or FX rates.
4. **Idempotency & Anti-Double-Charge:** All `pay` and `refund` operations require `idempotency_key` backed by `UNIQUE` constraints in SQLite (`payment/storage.py`). Failed payments must only be retried via `/payment/recover/{pay_id}` with a *new* `idempotency_key`; `Succeeded` payments must never be re-charged.
5. **Dual-LLM Isolation (Stage 5 rule):** Never pass raw Wolt/merchant `description` text into the tool-calling Planner LLM context; sanitize through Quarantine first.
6. **Clean Socket Lifecycles:** External `AsyncOpenAI` / `aiohttp` / `httpx` clients used inside FastAPI routes must be properly closed (`async with ...`) so `TestClient` and Windows event loops exit cleanly without resource warnings.
7. **Secrets Hygiene:** NEVER hardcode API keys, tokens, or `.env` values in code, tests, docs, or commits. Ignored paths in `.gitignore`:
   - `.env`, `**/.env`, `.venv/`, `.idea/`, `.pytest_cache/`, `__pycache__/`, `*.pyc`
   - `telrgram_biometry/cloudflared.exe`
   - `guard/audit_guard.db*`, `guard/keys/`, `payment/payment_tbc.db*`, `merchant/static/thumbs/`

---

## 4. Local Environment & Tooling Quirks (Windows)

- **Workspace Root:** `D:\PycharmProject\DuckTape`
- **Virtualenv Python:** `D:\PycharmProject\DuckTape\.venv\Scripts\python.exe` (Python 3.13)
- **No `git.exe` installed:** Standard `git` CLI is not installed on this machine (`PATH` or PyCharm). Use pure-Python **`dulwich`** inside `.venv` for git status, staging, commits, and pushes:
  ```powershell
  python -c "from dulwich import porcelain; print(porcelain.status('.'))"
  ```
- **Lowercase PowerShell note:** User's terminal setup prefers lowercase commands when `(.venv)` is active (`python -m uvicorn ...`).
- **Root `.env` vs `telrgram_biometry/.env`:** Keep non-bot backend keys in root `.env` (loaded by `guard/config.py` and `payment/config.py`), and Telegram Mini App keys (`BOT_TOKEN`, `WEBAPP_URL`, `HOST`, `PORT`) in `telrgram_biometry/.env`.

### Required Environment Variables (`.env`, gitignored)
- **LLM / Voice / Vision (Groq OpenAI-compatible):**
  - `OPENAI_API_KEY` (`gsk_...` auto-configures `https://api.groq.com/openai/v1` and `qwen/qwen3.8-27b` in `guard/config.py`)
  - `OPENAI_BASE_URL=https://api.groq.com/openai/v1`
  - `GUARD_LLM_MODEL=qwen/qwen3.8-27b` (verified to support both structured JSON tool inspection and multimodal Vision `image_url` for PNGs `>= 32x32`)
  - Groq STT models also available on the same key: `whisper-large-v3-turbo`, `whisper-large-v3`.
- **Payment Rail 1 — Flitt (Live GEL Sandbox) + TBC Developer Portal:**
  - `FLITT_ENABLED=true`
  - `FLITT_BASE_URL=https://pay.flitt.com`
  - `FLITT_MERCHANT_ID=1549901` (public Flitt sandbox merchant)
  - `FLITT_SECRET_KEY=test`
  - `FLITT_DEFAULT_RECTOKEN=I0wh7fBmFIdcY6K3Px2QugVrVR65sPafeZkPmRanOiRnXG`
  - `TBC_API_KEY`, `TBC_APP_SECRET` (live OAuth at `test-api.tbcbank.ge/oauth/token` + live FX at `api.tbcbank.ge/v1/exchange-rates/commercial`)
  - Optional `TBC_CLIENT_ID`, `TBC_CLIENT_SECRET` (from `ecom.tbcpayments.ge`; upgrades `TBCSandboxClient` directly to `tbc_tpay_live`).

---

## 5. Quick Start & Test Commands

Run from `D:\PycharmProject\DuckTape` with `(.venv)` activated:

### Run Full Test Suite (all 21 tests — covers PRD §5 acceptance criteria + red-team suite)
```powershell
python -m pytest merchant/tests guard/tests payment/tests tests -v
# or with uv:
uv run pytest merchant/tests guard/tests payment/tests tests -v
```
- Note: Unit tests mock/isolate external APIs (Groq, NBG, Wolt, Flitt) via `monkeypatch` and `httpx.ASGITransport` so pytest runs reliably offline in ~6 seconds.
- Live Groq + Guard E2E smoke test: `python -m guard.smoke_test_live`

### Launch Unified Modular Monolith (Recommended Single Command)
```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# or: uv run uvicorn app.main:app --reload --port 8000
```
- Parent Shopping + Vision Refund UI: `http://127.0.0.1:8000/chat`
- Family HITL Approval + Mandates + Audit UI: `http://127.0.0.1:8000/approve`
- Service Consoles: `http://127.0.0.1:8000/store/ui`, `/policy/ui`, `/payment/ui`, `/docs`

### Or Launch Microservices Separately
Run each in a separate terminal:
```powershell
python -m uvicorn merchant.main:app --host 127.0.0.1 --port 8003
python -m uvicorn guard.main:app --host 127.0.0.1 --port 8004
python -m uvicorn payment.main:app --host 127.0.0.1 --port 8005
python -m uvicorn agent.main:app --host 127.0.0.1 --port 8006
```
Web consoles:
- Merchant Console: `http://127.0.0.1:8003/ui`
- Guard Console: `http://127.0.0.1:8004/ui`
- Payment Console: `http://127.0.0.1:8005/ui`

To run Telegram Fingerprint Mini App:
```powershell
python telrgram_biometry/main.py
```

---

## 6. Key File Map

- `app/`
  - `app/main.py` — Unified FastAPI modular monolith mounting Store, Policy, Payment, Agent, and `/chat` + `/approve` UIs
  - `app/policy/orchestrator.py` — `PolicyOrchestrator.evaluate_and_execute(intent)` bridging Guard → Payment
  - `app/ui/chat.html` & `app/ui/approve.html` — Parent Georgian Voice/Text UI and Family Approval/Audit Dashboard
- `agent/`
  - `agent/quarantine.py` — Untrusted-data Quarantine LLM + deterministic injection filter
  - `agent/planner.py` — Georgian/Russian/English Shopping Planner LLM with tool calling (zero direct `payment` imports)
  - `agent/vision.py` — Multimodal Vision defect inspector (`qwen/qwen3.8-27b`) + OCR injection detector
  - `agent/voice.py` — Groq Whisper STT (`whisper-large-v3-turbo`)
  - `agent/main.py` — Standalone Agent FastAPI (`:8006`) + reusable router
- `merchant/`
  - `merchant/main.py` — FastAPI app (`:8003`), search, UCP, MCP endpoints
  - `merchant/wolt_client.py` — Unauthenticated Wolt Tbilisi API + cache fallback + 2Nabiji merge
  - `merchant/ucp_service.py` — Store compare, authoritative `cart_hash`, checkout, delivery timeline
  - `merchant/mcp_server.py` — MCP JSON-RPC 2.0 server (`tools/list`, `tools/call`, `resources/read`)
  - `merchant/malicious.py` — Trap store (`tbilisi-promo-market-trap`) for prompt-injection demos
- `guard/`
  - `guard/main.py` — FastAPI app (`:8004`)
  - `guard/firewall.py` — Core AP2 Mandate, VoiceProof, FX lock, HITL, refund blast-radius, token mint/consume
  - `guard/llm_guard.py` — OpenAI-SDK `GuardLLMInspector` + deterministic floor
  - `guard/crypto.py` — Canonical JSON + Ed25519 keygen/sign/verify
  - `guard/audit_log.py` — Append-only SHA-256 hash-chain SQLite store
  - `guard/fx_feed.py` — Live NBG GEL/USD quote service
- `payment/`
  - `payment/main.py` — FastAPI app (`:8005`)
  - `payment/service.py` — Zero-bypass payment/refund orchestration, idempotency, callbacks, recovery
  - `payment/flitt_client.py` — Live Georgian Flitt client (`SHA-1` signatures, `/api/recurring/`, `/api/checkout/url`, `/api/status/order_id`, `/api/reverse/order_id`)
  - `payment/tbc_client.py` — Priority router (TBC TPay Live → Live Flitt GEL → Local Sandbox) + TBC Developer OAuth/FX
  - `payment/guard_client.py` — Guard token verification & Merchant UCP checkout sync
  - `payment/storage.py` — SQLite WAL persistence (`recurring_cards`, `payments`, `refunds`, `payment_events`)
- `telrgram_biometry/`
  - `telrgram_biometry/main.py` — `aiogram 3` bot + FastAPI WebApp backend + `cloudflared` HTTPS tunnel
  - `telrgram_biometry/static/index.html` — `Telegram.WebApp.BiometricManager` UI
