from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.payment.adapter import payment_adapter

router = APIRouter(prefix="/api/payment", tags=["payment-contract"])


@router.post("/callback")
async def contract_payment_callback(payload: dict[str, Any]) -> dict[str, Any]:
    """Unified callback endpoint matching .env.example PAYMENT_CALLBACK_URL."""
    return await payment_adapter.handle_callback(payload)
