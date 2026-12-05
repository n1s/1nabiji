from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class GuardPaymentTokenPayload(BaseModel):
    token_type: str = "guard_payment_token"
    token_id: str
    mandate_id: str
    cart_id: str
    cart_hash: str
    merchant_id: str
    venue_slug: str
    payment_rail: str
    amount_gel: float
    amount_tetri: int
    amount_usdc: float
    fx_quote_id: str
    gel_per_usd: float
    delivery_address: str
    issued_at: str
    expires_at: str
    guard_public_key: str
    signature: str


class GuardRefundTokenPayload(BaseModel):
    token_type: str = "guard_refund_token"
    token_id: str
    mandate_id: str
    order_id: str
    item_id: str | None = None
    amount_gel: float
    amount_usdc: float
    photo_sha256: str
    issued_at: str
    expires_at: str
    guard_public_key: str
    signature: str


class PayRequest(BaseModel):
    payment_token: GuardPaymentTokenPayload | None = None
    idempotency_key: str = Field(..., min_length=4, max_length=128)
    rec_id: str | None = None
    order_id: str | None = None
    simulate_bank_error: Literal[
        "none", "insufficient_funds", "bank_timeout", "card_expired"
    ] = "none"
    async_mode: bool = False
    checkout_mode: Literal["recurring", "hosted_url"] = "recurring"
    sync_merchant_checkout: bool = False


class RecoverPaymentRequest(BaseModel):
    new_idempotency_key: str = Field(..., min_length=4, max_length=128)
    payment_token: GuardPaymentTokenPayload
    rec_id: str | None = None


class PayResponse(BaseModel):
    pay_id: str
    order_id: str
    cart_id: str
    mandate_id: str
    guard_token_id: str
    idempotency_key: str
    idempotent_replay: bool = False
    status: Literal[
        "Created", "Processing", "Succeeded", "Failed", "Returned", "PartialReturned"
    ]
    payment_rail: str = "tbc_sandbox_gel"
    amount_gel: float
    amount_tetri: int
    amount_usdc: float | None = None
    currency: str = "GEL"
    rec_id: str
    tbc_mode: str
    tbc_transaction_id: str | None = None
    tbc_rrn: str | None = None
    checkout_url: str | None = None
    solana_tx_sig: str | None = None
    solana_explorer_url: str | None = None
    solana_memo: str | None = None
    x402_trace: list[dict[str, Any]] = Field(default_factory=list)
    bank_error_code: str | None = None
    recovery_hint: str | None = None
    callback_received: bool = False
    poll_count: int = 0
    merchant_checkout: dict[str, Any] | None = None
    events: list[dict[str, Any]] = Field(default_factory=list)


class RefundExecuteRequest(BaseModel):
    refund_token: GuardRefundTokenPayload | None = None
    idempotency_key: str = Field(..., min_length=4, max_length=128)
    original_pay_id: str
    amount_gel: float | None = Field(default=None, gt=0)
    reason: str = "Confirmed item defect refund"


class RefundExecuteResponse(BaseModel):
    refund_id: str
    original_pay_id: str
    order_id: str
    guard_refund_token_id: str
    idempotency_key: str
    idempotent_replay: bool = False
    status: Literal["Returned", "PartialReturned", "Rejected"]
    refunded_gel: float
    refunded_usdc: float | None = None
    remaining_refundable_gel: float
    tbc_cancel_ref: str
    tbc_mode: str
    solana_tx_sig: str | None = None
    solana_explorer_url: str | None = None
    message: str


class TBCCallbackPayload(BaseModel):
    PaymentId: str
    Status: str
    ResultCode: str = "000"
    Amount: float | None = None
    TransactionId: str | None = None
    RRN: str | None = None
    Signature: str | None = None


class RegisterCardRequest(BaseModel):
    rec_id: str | None = None
    card_mask: str = "4421********8812"
    expiry: str = "12/28"
    holder: str = "NINO BERIDZE"
    flitt_rectoken: str | None = None
