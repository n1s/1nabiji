from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class QuarantinedProduct(BaseModel):
    """Sanitized product facts exposed to Planner LLM (raw untrusted descriptions removed)."""

    item_id: str
    name_ka: str = ""
    name_en: str = ""
    price_gel: float
    price_tetri: int
    merchant_id: str
    venue_slug: str
    venue_name: str = ""
    category: str = "grocery"
    unit_size: str | None = None
    in_stock: bool = True
    safe: bool = True
    injection_detected: bool = False
    injection_reason: str | None = None
    quarantine_method: str = "deterministic"
    fact_summary: str = ""


class QuarantineBatchResult(BaseModel):
    items: list[QuarantinedProduct] = Field(default_factory=list)
    safe_items: list[QuarantinedProduct] = Field(default_factory=list)
    flagged_count: int = 0
    used_llm: bool = False
    model: str = "deterministic-quarantine"


class AgentLLMConfigRequest(BaseModel):
    profile: Literal["cloud", "gemini", "openai", "local_qwen3"] | None = None
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None


class AgentChatRequest(BaseModel):
    session_id: str = "default_senior"
    message: str = Field(..., min_length=1, max_length=2000)
    language: Literal["auto", "ka", "ru", "en"] = "auto"
    channel: Literal["web_chat", "phone_call", "telegram", "api"] = "web_chat"
    caller_phone: str | None = None
    user_id: str = "parent_tbilisi_nino"
    raw_stt_text: str | None = None
    audio_path: str | None = None
    mandate_id: str | None = None
    preferred_rail: Literal["tbc_sandbox_gel", "solana_x402_escrow"] | None = None
    delivery_address: str = "Tbilisi, Rustaveli Ave 12"
    confirm_intent: bool = False
    checkout_mode: Literal["recurring", "hosted_url"] = "recurring"
    simulate_bank_error: Literal[
        "none", "insufficient_funds", "bank_timeout", "card_expired"
    ] = "none"


class BasketLineSummary(BaseModel):
    item_id: str
    name_ka: str
    name_en: str
    quantity: int
    unit_price_gel: float
    line_total_gel: float
    category: str = "grocery"
    merchant_id: str
    venue_slug: str


class BasketSummary(BaseModel):
    cart_id: str
    cart_hash: str
    merchant_id: str
    venue_slug: str
    venue_name: str
    subtotal_gel: float
    delivery_fee_gel: float
    total_gel: float
    delivery_address: str
    lines: list[BasketLineSummary] = Field(default_factory=list)


class AgentChatResponse(BaseModel):
    session_id: str
    language: str = "ka"
    reply_ka: str
    reply_en: str
    reply_ru: str = ""
    price_comparison_ka: str = ""
    price_comparison_en: str = ""
    mandate_id: str | None = None
    basket: BasketSummary | None = None
    awaiting_confirmation: bool = False
    policy_decision: str | None = None
    reason: str | None = None
    hitl_request_id: str | None = None
    pay_id: str | None = None
    order_id: str | None = None
    payment_status: str | None = None
    payment_rail: str | None = None
    amount_usdc: float | None = None
    checkout_url: str | None = None
    solana_tx_sig: str | None = None
    solana_explorer_url: str | None = None
    x402_trace: list[dict[str, Any]] = Field(default_factory=list)
    quarantine_flagged_count: int = 0
    quarantine_events: list[dict[str, Any]] = Field(default_factory=list)
    tool_trace: list[dict[str, Any]] = Field(default_factory=list)
    graph_nodes: list[str] = Field(default_factory=list)
    used_llm: bool = False
    model: str = "deterministic-planner"


class ChatMessageRecord(BaseModel):
    id: int
    message_id: str
    session_id: str
    turn_index: int
    role: Literal["user", "assistant", "system"]
    channel: str = "web_chat"
    language: str = "auto"
    text: str
    raw_stt_text: str | None = None
    audio_path: str | None = None
    latency_ms: int | None = None
    intent_action: str | None = None
    model: str | None = None
    used_llm: bool = False
    cart_id: str | None = None
    order_id: str | None = None
    pay_id: str | None = None
    policy_decision: str | None = None
    basket: BasketSummary | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class SessionSummaryRecord(BaseModel):
    session_id: str
    channel: str = "web_chat"
    caller_phone: str | None = None
    user_id: str = "parent_tbilisi_nino"
    mandate_id: str | None = None
    language: str = "auto"
    delivery_address: str = "Tbilisi, Rustaveli Ave 12"
    preferred_merchant: str | None = None
    last_order_id: str | None = None
    has_pending_basket: bool = False
    message_count: int = 0
    last_message_preview: str = ""
    started_at: str
    updated_at: str
    ended_at: str | None = None


class SessionHistoryResponse(BaseModel):
    session: SessionSummaryRecord | None = None
    messages: list[ChatMessageRecord] = Field(default_factory=list)
    exists: bool = False


class VisionDefectRequest(BaseModel):
    order_id: str
    pay_id: str | None = None
    mandate_id: str
    item_id: str | None = None
    item_price_gel: float | None = None
    requested_refund_gel: float = Field(..., gt=0)
    image_base64: str = ""
    image_mime: str = "image/png"
    user_note: str = ""
    execute_refund: bool = True


class VisionDefectVerdict(BaseModel):
    defect_detected: bool
    defect_type: str = "none"
    confidence: float = 0.0
    uncertain: bool = False
    recommended_refund_gel: float = 0.0
    visible_text_injection_flag: bool = False
    extracted_visible_text: str = ""
    summary_ka: str = ""
    summary_en: str = ""
    used_llm: bool = False
    model: str = "deterministic-vision"
    photo_sha256: str = ""
    proof_of_delivery: dict[str, Any] | None = None


class VisionRefundResponse(BaseModel):
    vision_verdict: VisionDefectVerdict
    policy_decision: str
    reason: str
    blocked_rules: list[str] = Field(default_factory=list)
    refund_result: dict[str, Any] | None = None
    dispute_dossier: dict[str, Any] | None = None
    audit_hash: str | None = None


class TranscribeResponse(BaseModel):
    text: str
    language: str = "ka"
    model: str
    used_stt: bool = True
