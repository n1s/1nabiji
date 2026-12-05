# ZariCart Payment — Rail 1: TBC Sandbox (GEL, Port 8005)

Stage 4 Payment execution service enforcing Guard Ed25519 tokens and TBC Bank Sandbox recurring payment flows.

## Features
- **Zero-Bypass Guard Enforcement**: rejects (`HTTP 403`) any payment or refund without a valid, unconsumed Ed25519 `PaymentToken` or `RefundToken` signed by Guard (`:8004`).
- **Idempotency Protection (`idempotency_key`)**: duplicate requests return the original settled receipt (`idempotent_replay=true`) without double-charging.
- **TBC Sandbox Integration**:
  - Authenticates against live TBC Developer Portal (`POST https://test-api.tbcbank.ge/oauth/token`) using `TBC_API_KEY` & `TBC_APP_SECRET`, and queries live TBC commercial USD/GEL rates.
  - Supports TPay Recurring Payments (`/v1/tpay/payments/execution` + `recId`), full/partial Cancel/Refund (`/v1/tpay/payments/{payId}/cancel`), and live TPay credentials (`TBC_CLIENT_ID`, `TBC_CLIENT_SECRET`) when merchant checkout IDs are set.
  - Bank rejection simulation (`insufficient_funds`, `bank_timeout`, `card_expired`) + safe recovery (`/payment/recover/{pay_id}`) with zero double charges.
  - Async webhook (`POST /payment/tbc/callback`) + automatic parallel fallback status polling (`GET /payment/tbc/status/{pay_id}`).

## Run
```powershell
python -m uvicorn payment.main:app --host 127.0.0.1 --port 8005 --reload
```
UI: `http://127.0.0.1:8005/ui`

## Tests
```powershell
python -m pytest payment/tests -v
```
