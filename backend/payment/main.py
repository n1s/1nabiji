from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from payment.config import settings
from payment.models import (
    PayRequest,
    PayResponse,
    RecoverPaymentRequest,
    RefundExecuteRequest,
    RefundExecuteResponse,
    RegisterCardRequest,
    TBCCallbackPayload,
)
from payment.service import PaymentService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

STATIC_UI = Path(__file__).resolve().parent / "static" / "index.html"
service = PaymentService()

app = FastAPI(
    title="ZariCart Payment — Rail 1 (TBC Sandbox GEL)",
    description=(
        "Autonomous TBC Bank GEL payment & refund rail. Rejects every request without "
        "a Guard-signed Ed25519 token, enforces idempotency_key anti-double-charge, "
        "supports recId recurring payments, bank-decline safe recovery, async webhook + polling."
    ),
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, Any]:
    tbc_live = await service.tbc.get_live_oauth_status()
    return {
        "ok": True,
        "service": "payment_tbc_plus_flitt",
        "guard_base_url": service.clients.guard_base_url,
        "tbc_developer_key_configured": service.tbc.has_developer_key,
        "tbc_live_oauth": tbc_live,
        "flitt_gateway": {
            "enabled": service.tbc.flitt.is_configured,
            "base_url": settings.flitt_base_url,
            "merchant_id": settings.flitt_merchant_id,
        },
        "solana_delegate": service.solana_delegate.key_isolation_info(),
        "recurring_cards_count": len(service.db.list_cards()),
    }


@app.get("/ui", include_in_schema=False)
async def payment_ui() -> FileResponse:
    return FileResponse(STATIC_UI)


@app.get("/")
async def root() -> dict[str, Any]:
    return {
        "service": "ZariCart Payment Rail 1 (Live Flitt GEL + TBC Sandbox)",
        "endpoints": {
            "ui": "/ui",
            "health": "/health",
            "cards": "GET/POST /payment/cards",
            "pay": "POST /payment/pay",
            "recover": "POST /payment/recover/{pay_id}",
            "refund": "POST /payment/refund",
            "tbc_callback": "POST /payment/tbc/callback",
            "flitt_callback": "POST /payment/flitt/callback",
            "status_poll": "GET /payment/tbc/status/{pay_id}",
            "history": "GET /payment/history",
        },
    }


@app.get("/payment/cards")
async def list_cards() -> dict[str, Any]:
    return {"cards": service.db.list_cards()}


@app.post("/payment/cards")
async def register_card(req: RegisterCardRequest) -> dict[str, Any]:
    rec_id = req.rec_id or f"rec_tbc_{uuid.uuid4().hex[:8]}"
    return service.db.upsert_card(
        rec_id,
        req.card_mask,
        req.expiry,
        req.holder,
        flitt_rectoken=req.flitt_rectoken,
    )


@app.delete("/payment/cards/{rec_id}")
async def delete_card(rec_id: str) -> dict[str, Any]:
    ok = service.db.delete_card(rec_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Card '{rec_id}' not found")
    return {"ok": True, "deleted_rec_id": rec_id}


@app.post("/payment/pay", response_model=PayResponse)
async def pay(req: PayRequest) -> PayResponse:
    return await service.pay(req)


@app.post("/payment/recover/{pay_id}", response_model=PayResponse)
async def recover_payment(pay_id: str, req: RecoverPaymentRequest) -> PayResponse:
    return await service.recover_failed_payment(pay_id, req)


@app.post("/payment/refund", response_model=RefundExecuteResponse)
async def refund(req: RefundExecuteRequest) -> RefundExecuteResponse:
    return await service.refund(req)


@app.post("/payment/tbc/callback")
async def tbc_callback(payload: TBCCallbackPayload) -> dict[str, Any]:
    return await service.handle_tbc_callback(payload)


@app.post("/payment/flitt/callback")
async def flitt_callback(payload: dict[str, Any]) -> dict[str, Any]:
    return await service.handle_flitt_callback(payload)


@app.get("/payment/tbc/status/{pay_id}", response_model=PayResponse)
async def tbc_status(pay_id: str) -> PayResponse:
    return await service.poll_status(pay_id)


@app.get("/payment/history")
async def history(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    return {
        "payments": service.db.list_payments(limit=limit),
        "refunds": service.db.list_refunds(limit=limit),
    }


if __name__ == "__main__":
    uvicorn.run(
        "payment.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )
