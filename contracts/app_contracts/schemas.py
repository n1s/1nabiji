"""API contract for 1nabiji.

Single source of truth for request/response models shared by every channel
(web UI, Telegram, voice). All agents build against these — channels and
modules must NOT define private duplicates.

Rules (from PRD.md §2, normative):
- app.agent never imports app.payment; money flows via policy.submit_payment_intent.
- Cart totals are recomputed from the store DB inside policy — the agent's
  claimed total is advisory only (see PaymentIntent.claimed_total_gel).
- Every decision is written to the append-only audit_logs table.
"""

from __future__ import annotations

from typing import Any

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

# --- Shared scalar types ---------------------------------------------------

Gel = Annotated[Decimal, Field(decimal_places=2, description="Amount in GEL")]
ProductID = Annotated[str, Field(min_length=1, max_length=64)]
OrderID = Annotated[str, Field(min_length=1, max_length=64)]
MandateID = Annotated[str, Field(min_length=1, max_length=64)]
ApprovalID = Annotated[str, Field(min_length=1, max_length=64)]


# --- Store -----------------------------------------------------------------

class Product(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: ProductID
    name: str = Field(description="Georgian display name")
    category: str
    price_gel: Gel
    stock: int = Field(ge=0)
    description: str
    injection_planted: bool = Field(
        default=False,
        description="True only for demo products where WE planted prompt-injection text",
    )


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200, description="Georgian search text")
    limit: int = Field(default=5, ge=1, le=20)


class CartItem(BaseModel):
    product_id: ProductID
    qty: int = Field(ge=1, le=99)


class Cart(BaseModel):
    cart_id: str
    items: list[CartItem]
    total_gel: Gel = Field(description="Computed by the store, not by the agent")


class OrderStatus(StrEnum):
    PENDING = "PENDING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    PAID = "PAID"
    FAILED = "FAILED"
    REFUNDED = "REFUNDED"
    BLOCKED = "BLOCKED"


class Order(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: OrderID
    items: list[CartItem]
    total_gel: Gel
    status: OrderStatus
    payment_id: str | None = None
    created_at: datetime


# --- Policy / mandates -----------------------------------------------------

class BlockedCategoriesUpdate(BaseModel):
    """Family member edits the mandate's blocked categories."""

    blocked_categories: list[str] = Field(
        description="Category slugs, e.g. ['alcohol', 'tobacco']", max_length=32
    )


class LimitsUpdate(BaseModel):
    """Family member edits the mandate's spending limits."""

    daily_limit_gel: Gel = Field(gt=0, description="New daily limit")
    hard_cap_gel: Gel | None = Field(default=None, gt=0)


class Mandate(BaseModel):
    id: MandateID
    principal: str = Field(description="The parent (beneficiary of the mandate)")
    beneficiary: str = Field(description="The family member who signed it")
    daily_limit_gel: Gel
    blocked_categories: list[str]
    allowed_addresses: list[str]
    expires_at: datetime
    signature: str = Field(description="HMAC over the canonical mandate JSON")


class MandateUpdate(BaseModel):
    """Patch the mutable mandate fields; limits/categories/history editing."""

    daily_limit_gel: Gel | None = None
    hard_cap_gel: Gel | None = None
    blocked_categories: list[str] | None = None
    allowed_addresses: list[str] | None = None


# --- Payment intent (agent -> policy, the ONLY money path) ------------------

class PaymentIntent(BaseModel):
    """Submitted by the agent to policy — the agent CANNOT pay directly."""

    mandate_id: MandateID
    cart_id: str
    claimed_total_gel: Gel = Field(
        description="Advisory only; policy recomputes from the store DB"
    )


class DecisionStatus(StrEnum):
    AUTO_APPROVED = "AUTO_APPROVED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    BLOCKED = "BLOCKED"


class Decision(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    intent_id: str
    status: DecisionStatus
    reason: str
    recomputed_total_gel: Gel | None = None
    order_id: OrderID | None = None


class ApprovalRequest(BaseModel):
    """Family member's response on /approve (web) or Telegram."""

    decision_id: str
    approve: bool
    # `guard.proof.issue(...)` — a short-lived, HMAC-signed statement that a
    # verification happened, bound to this request and amount. Above the
    # auto-approve limit the guard refuses an approval without one. A phone the
    # family enrolled sends `device_assertion` instead: {approver_id,
    # signature_b64, issued_at}, checked against its public key.
    approval_proof: str = ""
    device_assertion: dict[str, Any] | None = None


class ApprovalResult(BaseModel):
    decision_id: str
    order_id: OrderID | None
    status: OrderStatus
    reason: str


# --- Refund ----------------------------------------------------------------

class RefundRequest(BaseModel):
    order_id: OrderID
    reason: str


# --- Audit -----------------------------------------------------------------

class AuditEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: datetime
    actor: str = Field(description="agent | policy | payment | channel:<name>")
    action: str = Field(description="allow | escalate | block | pay | refund | ...")
    subject: str = Field(description="order/payment/mandate id or user ref")
    reason: str
    details: str | None = None
