# ZariCart Payment — Rail 1: Live Flitt (GEL) + TBC Sandbox (Port 8005)

Stage 4 Payment execution service enforcing Guard Ed25519 tokens and executing live GEL payments through **Georgian Flitt Gateway** (`https://pay.flitt.com`) + **TBC Developer Portal** OAuth/FX.

## Features
- **Zero-Bypass Guard Enforcement**: rejects (`HTTP 403`) any payment or refund without a valid, unconsumed Ed25519 `PaymentToken` or `RefundToken` signed by Guard (`:8004`).
- **Live Flitt GEL Gateway (`https://docs.flitt.com`)**:
  - `POST /api/recurring/` (`rectoken` host-to-host debit in GEL, routed through TBC Bank GE in sandbox).
  - `POST /api/checkout/url` (`checkout_mode="hosted_url"` returns a live hosted Flitt payment link).
  - `POST /api/status/order_id` & `POST /payment/flitt/callback` (SHA-1 verified status polling & webhook).
  - `POST /api/reverse/order_id` (live full/partial GEL refund reversal).
- **TBC Developer OAuth & Commercial FX**: live authentication against `test-api.tbcbank.ge/oauth/token` and live commercial USD/GEL rates, plus automatic live TPay upgrade when `TBC_CLIENT_ID`/`TBC_CLIENT_SECRET` are set.
- **Idempotency Protection (`idempotency_key`)**: duplicate requests return the original settled receipt (`idempotent_replay=true`) without double-charging.
- **Bank Decline Safe Recovery**: simulation presets (`insufficient_funds`, `bank_timeout`, `card_expired`) + safe `/payment/recover/{pay_id}` with zero double charges.

## Run
```powershell
python -m uvicorn payment.main:app --host 127.0.0.1 --port 8005 --reload
```
UI: `http://127.0.0.1:8005/ui`

## Tests
```powershell
python -m pytest payment/tests -v
```
