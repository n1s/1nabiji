# 1nabiji / ZariCart — Unified Modular Monolith Architecture

All services run cleanly inside [`app/main.py`](../app/main.py) (port `8000`) while preserving independent domain engines (`merchant/`, `guard/`, `payment/`, `agent/`) and thin contract facades (`app/*`) mapped to [`app/contracts/schemas.py`](../app/contracts/schemas.py).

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

- **`app/store/`** — Contract adapter (`/api/store/*`) wrapping `merchant/` (Wolt live + `cache.json` + 2Nabiji + UCP + MCP JSON-RPC 2.0).
- **`app/policy/`** — `PolicyOrchestrator` + contract router (`/api/policy/*`) bridging `guard/` firewall, Ed25519 AP2 mandates, NBG FX, HITL approvals, and SHA-256 audit log to `app.payment`.
- **`app/payment/`** — `PaymentProvider` adapter (`/api/payment/callback`) wrapping `payment/` (Live Georgian Flitt GEL sandbox + TBC OAuth/FX + idempotency). **Imported strictly by `app/policy/` only.**
- **`app/agent/`** — Facade (`/api/agent/*`) over `agent/` (OpenAI-compatible router with 1-line `LLM_PROFILE=local_qwen3`, `LangGraph` `StateGraph`, Quarantine LLM, Planner LLM, Vision LLM with courier `proof_of_delivery`).
- **`app/voice/`** — Unified STT/TTS gateway (`/api/voice/*`) supporting Groq Whisper (`whisper-large-v3-turbo`) and ElevenLabs (`eleven_v4` for Georgian `ka`) with browser Web Speech fallback.
- **`app/channels/telegram/`** — Migrated Telegram `BiometricManager` Mini App (`/api/channels/telegram/*` or `python -m app.channels.telegram`) wired directly into `PolicyOrchestrator` HITL approvals.
