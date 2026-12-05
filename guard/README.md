# ZariCart Guard — Deterministic Agent Firewall + OpenAI SDK Guard LLM (Port 8004)

Independent security & policy layer between the Planner Agent, Merchant Service (`:8003`), and Payment/Escrow Rails (`tbc_sandbox_gel` / `solana_x402_escrow`).

## Key Features
- **Ed25519 AP2 Mandates** (`POST /guard/mandates`, `GET /guard/mandates/{id}`): cryptographically signed family budget, merchant allowlist, category blocklist (`alcohol`, `tobacco`, `gift_card`), daily limit (`60 ₾`), auto-order limit (`40 ₾`), auto-refund limit (`25 ₾`), max orders/day (`2`), delivery address lock.
- **Canonical Merchant Verification**: independently queries Merchant `:8003` (`GET /ucp/carts/{cart_id}` & `POST /ucp/prices/verify`) so the planner agent can never spoof prices or store IDs.
- **Live NBG GEL/USD FX Feed** (`GET /guard/fx`): official `nbg.gov.ge` endpoint with 5-minute (`300s`) TTL + tamper detection (`>1.5%` deviation blocked).
- **Voice Gateway Intent Proof** (`POST /guard/voice-intent/sign`): Ed25519 signature bound to `cart_id` and `cart_hash`.
- **OpenAI SDK Guard LLM (`guard/llm_guard.py`)**: works with **any OpenAI-compatible provider** (`OpenAI`, `Gemini OpenAI-compat`, `Groq`, `OpenRouter`, `local vLLM/Qwen3`) via `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `GUARD_LLM_MODEL` (or live at `POST /guard/llm/config`). Includes a hard deterministic security floor + automatic offline fallback when no API key is configured.
- **HITL Escalation (`> 40 ₾`)**: pauses orders above `per_order_auto_limit_gel`, requiring `POST /guard/hitl/{hitl_id}/decide` before issuing a one-time Ed25519 `PaymentToken`.
- **Refund Blast-Radius Firewall** (`POST /guard/authorize/refund`): unique `order_id`, `photo_sha256` deduplication, `<= item_price_gel`, `<= 25 ₾` auto-refund (otherwise `DISPUTE_REQUIRED` dossier), and visual prompt-injection scan.
- **Append-Only Audit Log** (`GET /guard/audit`): SQLite WAL table with SHA-256 hash chain (`prev_hash` -> `entry_hash`) + `BEFORE UPDATE` / `BEFORE DELETE` SQLite triggers.

## Quick Run
```bash
# Optional: plug in any OpenAI-compatible provider key
set OPENAI_API_KEY=sk-...
set OPENAI_BASE_URL=https://api.openai.com/v1
set GUARD_LLM_MODEL=gpt-4o-mini

D:\PycharmProject\DuckTape\.venv\Scripts\python.exe -m uvicorn guard.main:app --host 127.0.0.1 --port 8004 --reload
```
Open interactive test console: `http://127.0.0.1:8004/ui`

## Tests
```bash
D:\PycharmProject\DuckTape\.venv\Scripts\python.exe -m pytest guard/tests -v
```
