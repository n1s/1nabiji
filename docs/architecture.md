# 1nabiji — Unified Modular Monolith Architecture

All services run inside [`backend/app/main.py`](../backend/app/main.py) (port `8000`) while preserving independent domain engines (`backend/{guard,merchant,payment,agent,solana_rail}/`) and thin contract facades (`backend/app/*`) bound to [`contracts/app_contracts/schemas.py`](../contracts/app_contracts/schemas.py).

## Architecture Overview

```mermaid
flowchart LR
  UI["Parent /chat + Family /approve + Voice"] --> AG["app.agent -> agent/ (LangGraph Dual-LLM + Vision)"]
  TG["app.channels.telegram (BiometricManager HITL)"] --> PO
  VO["app.voice (Whisper + ElevenLabs eleven_v4)"] --> AG
  AG -->|"MCP JSON-RPC 2.0 (POST /mcp)"| ST["app.store -> merchant/ (Wolt + 2Nabiji 1,444+)"]
  AG -->|"Intent only (NEVER calls payment)"| PO["app.policy -> guard/ (Ed25519 AP2 + NBG FX + Audit)"]
  PO -->|"Single-use Ed25519 Token"| PY["app.payment -> payment/ (Live Flitt GEL + TBC OAuth)"]
  PY -->|"Checkout Sync"| ST
```

## Module Map

- **`backend/app/store/`** — Contract adapter (`/api/store/*`) wrapping `merchant/` (Wolt live + `cache.json` + 2Nabiji + UCP + MCP JSON-RPC 2.0).
- **`backend/app/policy/`** — `PolicyOrchestrator` + contract router (`/api/policy/*`) bridging `guard/` firewall, Ed25519 AP2 mandates, NBG FX, HITL approvals, and SHA-256 audit log to `app.payment`.
- **`backend/app/payment/`** — `PaymentProvider` adapter (`/api/payment/callback`) wrapping `payment/` (Live Georgian Flitt GEL sandbox + TBC OAuth/FX + idempotency). **Imported strictly by `app/policy/` only.**
- **`backend/app/agent/`** — Facade (`/api/agent/*`) over `agent/` (OpenAI-compatible router with 1-line `LLM_PROFILE=local_qwen3`, `LangGraph` `StateGraph`, Quarantine LLM, Planner LLM, Vision LLM with courier `proof_of_delivery`).
- **`backend/app/voice/`** — Unified STT/TTS gateway (`/api/voice/*`) supporting Groq Whisper (`whisper-large-v3-turbo`) and ElevenLabs (`eleven_v4` for Georgian `ka`) with browser Web Speech fallback.
- **`backend/app/channels/telegram/`** — Migrated Telegram `BiometricManager` Mini App (`/api/channels/telegram/*` or `python -m app.channels.telegram` (from the repo root with `PYTHONPATH=backend:contracts`)) wired directly into `PolicyOrchestrator` HITL approvals.

- **`backend/app/security.py`** — access guard: password login (`FRONT_PASS`) with a signed HttpOnly cookie, plus a per-IP rate limit. Exempts `/health`, `/static`, `/login`, and the Telegram callback paths.
- **`client/`** — static only (no secrets, no business rules): parent chat at `/`, family dashboard at `/family`, password page at `/login`, and the Telegram BiometricManager approval sheet. Served by the app's `/static` mount in dev and proxied by Caddy in production.

## Deployment shape

```
Caddy :443  dev.heybatumi.com
  └── reverse_proxy 127.0.0.1:8000   (uvicorn, 1 worker)
      └── systemd 1nabiji.service     (no Docker, MemoryMax 512M)
systemd 1nabiji-telegram.service      (bot + Mini App on 127.0.0.1:8099)
```

`scripts/deploy.sh` exports `origin/master`, rsyncs it, deletes stale pre-split
copies, asserts the split imports resolve, restarts both services and smoke-tests
`/health`. See [`branches.md`](branches.md) for the branch policy and the
deployment hazard it guards against.
