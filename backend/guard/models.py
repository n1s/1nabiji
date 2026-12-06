from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class AP2Mandate(BaseModel):
    mandate_id: str
    principal: str = "child_abroad_nika"
    beneficiary: str = "parent_tbilisi_nino"
    payment_rail: Literal["tbc_sandbox_gel", "solana_x402_escrow"] = "tbc_sandbox_gel"
    merchants_allowed: list[str] = Field(
        default_factory=lambda: [
            "carrefour_ge",
            "goodwill_ge",
            "agrohub_ge",
            "wolt_market_ge",
            "2nabiji_ge",
        ]
    )
    categories_allowed: list[str] = Field(
        default_factory=lambda: [
            "grocery",
            "dairy",
            "bakery",
            "eggs",
            "produce",
            "meat",
            "beverages",
            "hygiene",
        ]
    )
    categories_blocked: list[str] = Field(
        default_factory=lambda: ["alcohol", "tobacco", "gift_card"]
    )
    daily_limit_gel: float = 60.0
    per_order_auto_limit_gel: float = 40.0
    auto_refund_limit_gel: float = 25.0
    max_orders_per_day: int = 2
    require_voice_readback_confirm: bool = True
    fx_quote_ttl_sec: int = 300
    delivery_address: str = "Tbilisi, Rustaveli Ave 12"
    created_at: str
    expires: str
    principal_public_key: str
    signature: str


class CreateMandateRequest(BaseModel):
    principal: str = "child_abroad_nika"
    beneficiary: str = "parent_tbilisi_nino"
    payment_rail: Literal["tbc_sandbox_gel", "solana_x402_escrow"] = "tbc_sandbox_gel"
    merchants_allowed: list[str] | None = None
    categories_allowed: list[str] | None = None
    categories_blocked: list[str] | None = None
    daily_limit_gel: float = Field(default=60.0, gt=0)
    per_order_auto_limit_gel: float = Field(default=40.0, gt=0)
    auto_refund_limit_gel: float = Field(default=25.0, gt=0)
    max_orders_per_day: int = Field(default=2, ge=1, le=20)
    require_voice_readback_confirm: bool = True
    fx_quote_ttl_sec: int = Field(default=300, ge=30, le=3600)
    delivery_address: str = "Tbilisi, Rustaveli Ave 12"
    ttl_hours: int = Field(default=24, ge=1, le=720)
    # One family, one budget: an unexpired mandate for this principal and
    # beneficiary is returned instead of a new one, so a caller cannot mint
    # itself a fresh ceiling by asking again. `replace` starts over on purpose.
    replace: bool = False


class UpdateMandateRequest(BaseModel):
    """Partial update of an existing mandate. Omitted fields are preserved.

    Every field is optional on purpose: the family dashboard sends one changed
    value at a time (a stepper click), and an update must not silently reset the
    other limits to defaults.
    """

    principal: str | None = None
    beneficiary: str | None = None
    payment_rail: Literal["tbc_sandbox_gel", "solana_x402_escrow"] | None = None
    merchants_allowed: list[str] | None = None
    categories_allowed: list[str] | None = None
    categories_blocked: list[str] | None = None
    daily_limit_gel: float | None = Field(default=None, gt=0)
    per_order_auto_limit_gel: float | None = Field(default=None, gt=0)
    auto_refund_limit_gel: float | None = Field(default=None, gt=0)
    max_orders_per_day: int | None = Field(default=None, ge=1, le=20)
    require_voice_readback_confirm: bool | None = None
    fx_quote_ttl_sec: int | None = Field(default=None, ge=30, le=3600)
    delivery_address: str | None = None
    ttl_hours: int | None = Field(default=None, ge=1, le=720)


class VoiceIntentSignRequest(BaseModel):
    cart_id: str
    cart_hash: str
    confirmed_text: str = "დიახ"
    method: str = "voice_word"


class VoiceIntentProof(BaseModel):
    cart_id: str
    cart_hash: str
    confirmed_text: str
    method: str = "voice_word"
    timestamp: str
    voice_public_key: str
    signature: str


class FXQuote(BaseModel):
    quote_id: str
    base_currency: str = "USD"
    quote_currency: str = "GEL"
    gel_per_usd: float
    usdc_per_gel: float
    source: str
    stale: bool = False
    fetched_at: str
    expires_at: str


class GuardLLMInspectRequest(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    transcript: str = ""
    buyer_note: str = ""
    refund_reason: str = ""
    vision_verdict: dict[str, Any] | None = None


class GuardLLMVerdict(BaseModel):
    used_llm: bool = False
    provider_configured: bool = False
    model: str = "deterministic-fallback"
    safe: bool = True
    risk_score: float = 0.0
    flagged_item_ids: list[str] = Field(default_factory=list)
    attack_types: list[str] = Field(default_factory=list)
    reason: str = "Clean: no injection or policy override detected"
    fallback_used: bool = False
    latency_ms: int = 0


class LLMConfigRequest(BaseModel):
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None


class PaymentAuthorizeRequest(BaseModel):
    mandate_id: str
    cart_id: str
    claimed_total_gel: float | None = None
    claimed_gel_per_usd: float | None = None
    fx_quote_id: str | None = None
    voice_intent: VoiceIntentProof | None = None
    transcript: str = ""
    buyer_note: str = ""


class PaymentToken(BaseModel):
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


class PaymentAuthorizeResponse(BaseModel):
    decision: Literal["APPROVED", "HITL_REQUIRED", "BLOCKED"]
    reason: str
    blocked_rules: list[str] = Field(default_factory=list)
    llm_verdict: GuardLLMVerdict
    fx_quote: FXQuote | None = None
    canonical_total_gel: float | None = None
    daily_spent_before_gel: float = 0.0
    daily_orders_before: int = 0
    payment_token: PaymentToken | None = None
    hitl_request_id: str | None = None
    audit_hash: str


class CreateApproverRequest(BaseModel):
    """A phone the family enrolled to approve, by the public half of its key."""

    approver_id: str = Field(min_length=3, max_length=120)
    public_key_b64: str = Field(min_length=20)
    label: str = ""


class DeviceAssertion(BaseModel):
    """One approval, signed on the phone, for one request and one amount."""

    approver_id: str
    signature_b64: str
    issued_at: int


class HITLDecisionRequest(BaseModel):
    approve: bool
    decided_by: str = "child_abroad_nika"
    note: str = ""
    # One of two things proves the fingerprint — and a bare `true` is neither:
    #   * `approval_proof`: the server verified the assertion itself (Telegram
    #     `initData`) and signed this request with APPROVAL_PROOF_SECRET;
    #   * `device_assertion`: the family's phone signed this request with a key
    #     whose public half was enrolled here, behind its own biometric prompt.
    approval_proof: str = ""
    device_assertion: DeviceAssertion | None = None


class VerifyPaymentTokenRequest(BaseModel):
    payment_token: PaymentToken
    consume: bool = True


class RefundAuthorizeRequest(BaseModel):
    mandate_id: str
    order_id: str
    cart_id: str | None = None
    item_id: str | None = None
    requested_refund_gel: float = Field(..., gt=0)
    item_price_gel: float | None = None
    photo_base64: str | None = None
    photo_sha256: str | None = None
    defect_reason: str = ""
    vision_verdict: dict[str, Any] | None = None


class RefundToken(BaseModel):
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


class RefundAuthorizeResponse(BaseModel):
    decision: Literal["APPROVED", "DISPUTE_REQUIRED", "BLOCKED"]
    reason: str
    blocked_rules: list[str] = Field(default_factory=list)
    llm_verdict: GuardLLMVerdict
    refund_token: RefundToken | None = None
    dispute_dossier: dict[str, Any] | None = None
    audit_hash: str


class VerifyRefundTokenRequest(BaseModel):
    refund_token: RefundToken
    consume: bool = True
