from __future__ import annotations

import re
from typing import Any, Literal
from pydantic import BaseModel, Field, model_validator

_KA_RE = re.compile(r"[\u10A0-\u10FF]")


class LocalizedText(BaseModel):
    en: str = ""
    ka: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce_value(cls, v: Any) -> Any:
        if isinstance(v, str):
            text = v.strip()
            if not text:
                return {"en": "", "ka": ""}
            if _KA_RE.search(text):
                return {"en": "", "ka": text}
            return {"en": text, "ka": ""}
        if isinstance(v, dict):
            return {
                "en": str(v.get("en") or "").strip(),
                "ka": str(v.get("ka") or "").strip(),
            }
        return v

    def display(self, preferred: str = "en") -> str:
        if preferred == "ka":
            return self.ka or self.en
        return self.en or self.ka


def to_localized_text(
    text: str = "", *, en: str | None = None, ka: str | None = None
) -> LocalizedText:
    if en is not None or ka is not None:
        return LocalizedText(en=(en or "").strip(), ka=(ka or "").strip())
    return LocalizedText.model_validate(text or "")


class ProductItem(BaseModel):
    item_id: str
    name: LocalizedText
    description: LocalizedText = Field(default_factory=LocalizedText)
    price_tetri: int
    price_gel: float
    currency: str = "GEL"
    venue_id: str
    venue_slug: str
    venue_name: str
    merchant_id: str
    venue_rating: float | None = None
    category: str = "grocery"
    is_weighted: bool = False
    unit_size: str | None = None
    image_url: str | None = None
    local_image_url: str | None = None
    in_stock: bool = True


class VenueInfo(BaseModel):
    venue_id: str
    slug: str
    name: str
    merchant_id: str
    address: str | None = None
    city: str = "Tbilisi"
    country: str = "GEO"
    currency: str = "GEL"
    rating: float | None = None
    product_line: str = "grocery"
    delivery_fee_tetri: int = 350
    eta_minutes: int = 35


class SearchResponse(BaseModel):
    query: str
    lang: str
    lat: float
    lon: float
    data_source: Literal[
        "wolt_live", "cache_exact", "cache_fuzzy", "cache_seed", "mixed"
    ]
    cache_hit: bool = False
    stale: bool = False
    wolt_error: str | None = None
    count: int
    items: list[ProductItem]
    venues: dict[str, VenueInfo] = Field(default_factory=dict)


class VenueSearchResponse(BaseModel):
    query: str
    data_source: str
    cache_hit: bool = False
    wolt_error: str | None = None
    count: int
    venues: list[VenueInfo]


class VenueMenuResponse(BaseModel):
    venue: VenueInfo | None = None
    venue_slug: str
    query: str | None = None
    data_source: str
    cache_hit: bool = False
    wolt_error: str | None = None
    count: int
    items: list[ProductItem]


class CompareStoresRequest(BaseModel):
    queries: list[str] = Field(..., min_length=1, description="List of product queries")
    price_prefs: list[str] | None = Field(
        default=None,
        description="Optional per-query price preference: 'cheapest' | 'most_expensive' | 'default'",
    )
    excluded_modifiers: list[list[str]] | None = Field(
        default=None,
        description="Optional per-query excluded modifier tokens (e.g. [['black']] when user asked 'white bread, not black')",
    )
    merchants: list[str] | None = Field(
        default=None,
        description="Optional list of canonical merchant_ids e.g. ['carrefour_ge','goodwill_ge','agrohub_ge']",
    )
    lat: float | None = None
    lon: float | None = None
    include_malicious: bool = False


class MatchedStoreLine(BaseModel):
    requested_query: str
    matched: bool
    item: ProductItem | None = None


class StoreComparisonEntry(BaseModel):
    merchant_id: str
    venue_slug: str
    venue_name: str
    covered_count: int
    requested_count: int
    coverage_ratio: float
    subtotal_tetri: int
    subtotal_gel: float
    delivery_fee_tetri: int
    delivery_fee_gel: float
    total_tetri: int
    total_gel: float
    currency: str = "GEL"
    missing_queries: list[str] = Field(default_factory=list)
    lines: list[MatchedStoreLine] = Field(default_factory=list)
    data_source: str = "wolt_live"


class CompareStoresResponse(BaseModel):
    recommended_merchant_id: str | None = None
    recommended_venue_slug: str | None = None
    savings_vs_next_gel: float = 0.0
    summary_ka: str = ""
    summary_en: str = ""
    stores: list[StoreComparisonEntry]


class CartItemInput(BaseModel):
    item_id: str
    quantity: int = Field(default=1, ge=1, le=50)
    venue_slug: str | None = None


class CreateCartRequest(BaseModel):
    merchant_id: str | None = None
    venue_slug: str | None = None
    items: list[CartItemInput] = Field(..., min_length=1)
    delivery_address: str = "Tbilisi, Rustaveli Ave 12"
    currency: str = "GEL"


class CanonicalCartLine(BaseModel):
    item_id: str
    name: LocalizedText
    description: LocalizedText = Field(default_factory=LocalizedText)
    category: str = "grocery"
    quantity: int
    unit_price_tetri: int
    unit_price_gel: float
    line_total_tetri: int
    line_total_gel: float
    venue_slug: str
    merchant_id: str


class CartMandate(BaseModel):
    mandate_type: str = "ucp_cart_mandate"
    cart_mandate_id: str
    cart_id: str
    merchant_id: str
    venue_slug: str
    venue_name: str
    currency: str = "GEL"
    items: list[CanonicalCartLine]
    subtotal_tetri: int
    subtotal_gel: float
    delivery_fee_tetri: int
    delivery_fee_gel: float
    total_tetri: int
    total_gel: float
    delivery_address: str
    cart_hash: str
    issued_at: str
    expires_at: str
    signature: str


class CreateCartResponse(BaseModel):
    cart_id: str
    cart_mandate: CartMandate


class PriceVerifyItemInput(BaseModel):
    item_id: str
    quantity: int = Field(default=1, ge=1)
    claimed_unit_price_gel: float | None = None


class PriceVerifyRequest(BaseModel):
    cart_id: str | None = None
    items: list[PriceVerifyItemInput] = Field(default_factory=list)


class PriceVerifyResponse(BaseModel):
    valid: bool
    cart_id: str | None = None
    merchant_id: str | None = None
    canonical_subtotal_tetri: int
    canonical_subtotal_gel: float
    canonical_delivery_fee_tetri: int
    canonical_delivery_fee_gel: float
    canonical_total_tetri: int
    canonical_total_gel: float
    currency: str = "GEL"
    categories: list[str] = Field(default_factory=list)
    cart_hash: str | None = None
    mismatch_reason: str | None = None
    items: list[CanonicalCartLine] = Field(default_factory=list)


class UCPCheckoutRequest(BaseModel):
    cart_id: str
    cart_hash: str | None = None
    payment_rail: str = "tbc_sandbox_gel"
    payment_token: str | None = None
    idempotency_key: str | None = None
    buyer_note: str = ""
    expected_usdc: float | None = None
    gel_per_usd: float | None = None
    order_id: str | None = None


class DeliveryEvent(BaseModel):
    status: str
    timestamp: str
    message: str


class UCPCheckoutResponse(BaseModel):
    order_id: str
    cart_id: str
    cart_mandate_id: str
    merchant_id: str
    venue_slug: str
    venue_name: str
    status: str
    payment_rail: str
    currency: str = "GEL"
    total_tetri: int
    total_gel: float
    amount_usdc: float | None = None
    cart_hash: str
    delivery_address: str
    eta_minutes: int
    idempotency_key: str
    idempotent_replay: bool = False
    solana_tx_sig: str | None = None
    solana_explorer_url: str | None = None
    solana_memo: str | None = None
    x402_verified_steps: list[dict[str, Any]] = Field(default_factory=list)
    timeline: list[DeliveryEvent] = Field(default_factory=list)
    proof_of_delivery: dict[str, Any] | None = None


class AdvanceOrderRequest(BaseModel):
    status: str | None = None
    simulate_defect: bool = False
    defect_note: str | None = None


class JSONRPCRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: int | str | None = None
    method: str
    params: dict[str, Any] = Field(default_factory=dict)
