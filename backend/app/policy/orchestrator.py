from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable, Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app_contracts.schemas import (
    ApprovalRequest,
    ApprovalResult,
    AuditEntry,
    Decision,
    DecisionStatus,
    OrderStatus,
    PaymentIntent,
)
from app.payment.adapter import FlittTBCPaymentAdapter
from guard import main as guard_main

def _internal_auth_headers() -> dict[str, str]:
    """Credentials for in-process ASGI calls when the access guard is enabled.

    The monolith talks to itself through httpx.ASGITransport (http://monolith.local),
    which still runs the middleware stack — so internal calls need the same
    Authorization header an external client would send. Derived from env at call
    time so tests and deployments stay in sync.
    """
    import base64 as _b64
    import os as _os

    user = _os.getenv("BASIC_AUTH_USER", "")
    password = _os.getenv("FRONT_PASS", "") or _os.getenv("BASIC_AUTH_PASS", "")
    if not (user and password):
        return {}
    token = _b64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


logger = logging.getLogger("1nabiji.policy")


class PolicyEvaluateRequest(BaseModel):
    mandate_id: str
    cart_id: str
    fx_quote_id: str | None = None
    claimed_total_gel: float | None = None
    claimed_gel_per_usd: float | None = None
    transcript: str = ""
    buyer_note: str = ""
    voice_intent: dict[str, Any] | None = None
    idempotency_key: str | None = None
    rec_id: str | None = None
    checkout_mode: Literal["recurring", "hosted_url"] = "recurring"
    simulate_bank_error: Literal[
        "none", "insufficient_funds", "bank_timeout", "card_expired"
    ] = "none"
    sync_merchant_checkout: bool = True


class PolicyHITLApproveRequest(BaseModel):
    approve: bool = True
    decided_by: str = "child_abroad_nika"
    note: str = ""
    # Issued by whoever verified the assertion (`guard.proof.issue`); the guard
    # checks it against this request and its amount before a payment token exists.
    approval_proof: str = ""
    # A phone the family enrolled signs the request; the guard checks it against
    # that phone's public key. Same meaning as `approval_proof`, other proof.
    device_assertion: dict[str, Any] | None = None
    idempotency_key: str | None = None
    checkout_mode: Literal["recurring", "hosted_url"] = "recurring"
    sync_merchant_checkout: bool = True


class PolicyRefundRequest(BaseModel):
    mandate_id: str
    order_id: str
    pay_id: str | None = None
    item_id: str | None = None
    item_price_gel: float | None = None
    requested_refund_gel: float = Field(..., gt=0)
    defect_reason: str = "Damaged item on delivery"
    photo_base64: str | None = None
    photo_sha256: str | None = None
    vision_verdict: dict[str, Any] | None = None
    idempotency_key: str | None = None
    execute_refund: bool = True


HITLNotifier = Callable[[str, float, str], Awaitable[None]]


class PolicyOrchestrator:
    """Implements PRD §2 & §4 `evaluate_and_execute(intent)` bridging Guard -> `app.payment`."""

    def __init__(
        self,
        *,
        guard_base_url: str = "http://guard.local",
        payment_base_url: str = "http://payment.local",
        guard_transport: httpx.AsyncBaseTransport | None = None,
        payment_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.guard_base_url = guard_base_url.rstrip("/")
        self.payment_base_url = payment_base_url.rstrip("/")
        self.guard_transport = guard_transport
        self.payment_transport = payment_transport
        self._hitl_notifiers: list[HITLNotifier] = []

    def register_hitl_notifier(self, cb: HITLNotifier) -> None:
        if cb not in self._hitl_notifiers:
            self._hitl_notifiers.append(cb)

    async def _notify_hitl(self, hitl_id: str | None, total_gel: float, reason: str) -> None:
        if not hitl_id:
            return
        for cb in self._hitl_notifiers:
            try:
                await cb(hitl_id, total_gel, reason)
            except Exception as exc:
                logger.warning("HITL notifier failed (%s): %s", hitl_id, exc)

    def _guard_client(self) -> httpx.AsyncClient:
        kw: dict[str, Any] = {"base_url": self.guard_base_url, "timeout": 12.0, "headers": _internal_auth_headers()}
        if self.guard_transport is not None:
            kw["transport"] = self.guard_transport
        else:
            kw["transport"] = httpx.ASGITransport(app=guard_main.app)
        return httpx.AsyncClient(**kw)

    def _payment_adapter(self) -> FlittTBCPaymentAdapter:
        return FlittTBCPaymentAdapter(
            payment_base_url=self.payment_base_url,
            transport=self.payment_transport,
        )

    async def evaluate_and_execute(self, req: PolicyEvaluateRequest) -> dict[str, Any]:
        guard_payload = {
            "mandate_id": req.mandate_id,
            "cart_id": req.cart_id,
            "fx_quote_id": req.fx_quote_id,
            "claimed_total_gel": req.claimed_total_gel,
            "claimed_gel_per_usd": req.claimed_gel_per_usd,
            "transcript": req.transcript,
            "buyer_note": req.buyer_note,
            "voice_intent": req.voice_intent,
        }
        async with self._guard_client() as g_client:
            g_resp = await g_client.post("/guard/authorize/payment", json=guard_payload)
            g_resp.raise_for_status()
            guard_data = g_resp.json()

        decision = guard_data.get("decision")
        if decision == "HITL_REQUIRED":
            await self._notify_hitl(
                guard_data.get("hitl_request_id"),
                float(guard_data.get("canonical_total_gel") or 0.0),
                str(guard_data.get("reason") or ""),
            )

        if decision != "APPROVED" or not guard_data.get("payment_token"):
            return {
                "decision": decision,
                "reason": guard_data.get("reason"),
                "hitl_request_id": guard_data.get("hitl_request_id"),
                "guard_response": guard_data,
                "payment": None,
            }

        idem = req.idempotency_key or f"pol_{uuid.uuid4().hex[:12]}"
        pay_data = await self._payment_adapter().create_payment(
            payment_token=guard_data["payment_token"],
            idempotency_key=idem,
            rec_id=req.rec_id,
            checkout_mode=req.checkout_mode,
            simulate_bank_error=req.simulate_bank_error,
            sync_merchant_checkout=req.sync_merchant_checkout,
        )

        return {
            "decision": "APPROVED",
            "reason": guard_data.get("reason"),
            "guard_response": guard_data,
            "payment": pay_data,
        }

    async def evaluate_intent(self, intent: PaymentIntent) -> Decision:
        """PRD §4 / `app_contracts.schemas` contract wrapper around `evaluate_and_execute`."""
        res = await self.evaluate_and_execute(
            PolicyEvaluateRequest(
                mandate_id=intent.mandate_id,
                cart_id=intent.cart_id,
                claimed_total_gel=float(intent.claimed_total_gel),
            )
        )
        raw_dec = str(res.get("decision") or "BLOCKED")
        g_resp = res.get("guard_response") or {}
        pay = res.get("payment") or {}
        mc = pay.get("merchant_checkout") or {}

        if raw_dec == "APPROVED":
            status = DecisionStatus.AUTO_APPROVED
        elif raw_dec == "HITL_REQUIRED":
            status = DecisionStatus.AWAITING_APPROVAL
        else:
            status = DecisionStatus.BLOCKED

        recomputed = g_resp.get("canonical_total_gel")
        return Decision(
            intent_id=str(
                res.get("hitl_request_id")
                or (g_resp.get("payment_token") or {}).get("token_id")
                or f"dec_{uuid.uuid4().hex[:10]}"
            ),
            status=status,
            reason=str(res.get("reason") or ""),
            recomputed_total_gel=(
                Decimal(f"{float(recomputed):.2f}") if recomputed is not None else None
            ),
            order_id=mc.get("order_id") or pay.get("order_id"),
        )

    async def approve_hitl_and_execute(
        self, hitl_id: str, req: PolicyHITLApproveRequest
    ) -> dict[str, Any]:
        note = req.note or ""
        if (req.approval_proof or req.device_assertion) and "biometric" not in note.lower():
            note = (f"{note} [Biometry Verified]").strip()

        async with self._guard_client() as g_client:
            g_resp = await g_client.post(
                f"/guard/hitl/{hitl_id}/decide",
                json={
                    "approve": req.approve,
                    "decided_by": req.decided_by,
                    "note": note,
                    # Guard refuses above-auto-limit approvals without a proof
                    # it can verify itself.
                    "approval_proof": req.approval_proof,
                    "device_assertion": req.device_assertion,
                },
            )
            if g_resp.status_code == 404:
                raise HTTPException(status_code=404, detail=f"HITL '{hitl_id}' not found")
            if g_resp.status_code == 400:
                raise HTTPException(
                    status_code=400, detail=g_resp.json().get("detail", "Invalid HITL state")
                )
            g_resp.raise_for_status()
            guard_data = g_resp.json()

        if (
            not req.approve
            or guard_data.get("decision") != "APPROVED"
            or not guard_data.get("payment_token")
        ):
            return {
                "decision": guard_data.get("decision"),
                "reason": guard_data.get("reason"),
                "guard_response": guard_data,
                "payment": None,
            }

        idem = req.idempotency_key or f"hitl_pay_{uuid.uuid4().hex[:12]}"
        pay_data = await self._payment_adapter().create_payment(
            payment_token=guard_data["payment_token"],
            idempotency_key=idem,
            checkout_mode=req.checkout_mode,
            sync_merchant_checkout=req.sync_merchant_checkout,
        )

        return {
            "decision": "APPROVED",
            "reason": guard_data.get("reason"),
            "biometric_verified": bool(req.approval_proof or req.device_assertion),
            "guard_response": guard_data,
            "payment": pay_data,
        }

    async def decide_approval(
        self,
        req: ApprovalRequest,
        *,
        decided_by: str = "family_member",
        approval_proof: str = "",
    ) -> ApprovalResult:
        res = await self.approve_hitl_and_execute(
            req.decision_id,
            PolicyHITLApproveRequest(
                approve=req.approve,
                decided_by=decided_by,
                approval_proof=req.approval_proof or approval_proof,
                device_assertion=req.device_assertion,
            ),
        )
        pay = res.get("payment") or {}
        mc = pay.get("merchant_checkout") or {}
        if res.get("decision") == "APPROVED" and pay.get("status") == "Succeeded":
            ord_status = OrderStatus.PAID
        elif res.get("decision") == "APPROVED" and pay.get("status") == "Failed":
            ord_status = OrderStatus.FAILED
        else:
            ord_status = OrderStatus.BLOCKED
        return ApprovalResult(
            decision_id=req.decision_id,
            order_id=mc.get("order_id") or pay.get("order_id"),
            status=ord_status,
            reason=str(res.get("reason") or ""),
        )

    async def evaluate_and_execute_refund(self, req: PolicyRefundRequest) -> dict[str, Any]:
        guard_payload = {
            "mandate_id": req.mandate_id,
            "order_id": req.order_id,
            "item_id": req.item_id,
            "item_price_gel": req.item_price_gel,
            "requested_refund_gel": req.requested_refund_gel,
            "defect_reason": req.defect_reason,
            "photo_base64": req.photo_base64,
            "photo_sha256": req.photo_sha256,
            "vision_verdict": req.vision_verdict,
        }
        async with self._guard_client() as g_client:
            g_resp = await g_client.post("/guard/authorize/refund", json=guard_payload)
            g_resp.raise_for_status()
            guard_data = g_resp.json()

        decision = guard_data.get("decision")
        if (
            decision != "APPROVED"
            or not guard_data.get("refund_token")
            or not req.execute_refund
            or not req.pay_id
        ):
            return {
                "decision": decision,
                "reason": guard_data.get("reason"),
                "guard_response": guard_data,
                "refund": None,
            }

        idem = req.idempotency_key or f"ref_{uuid.uuid4().hex[:12]}"
        refund_data = await self._payment_adapter().refund_payment(
            refund_token=guard_data["refund_token"],
            idempotency_key=idem,
            original_pay_id=req.pay_id,
            amount_gel=req.requested_refund_gel,
            reason=req.defect_reason,
        )

        return {
            "decision": "APPROVED",
            "reason": guard_data.get("reason"),
            "guard_response": guard_data,
            "refund": refund_data,
        }

    async def list_audit_entries(self, limit: int = 100) -> list[AuditEntry]:
        async with self._guard_client() as g_client:
            resp = await g_client.get(f"/guard/audit?limit={limit}")
            resp.raise_for_status()
            raw_entries = resp.json().get("entries") or []

        out: list[AuditEntry] = []
        for idx, e in enumerate(raw_entries, start=1):
            ts_raw = e.get("timestamp")
            try:
                at = datetime.fromisoformat(ts_raw) if ts_raw else datetime.now(timezone.utc)
            except Exception:
                at = datetime.now(timezone.utc)
            det = e.get("details") or {}
            subject = str(
                det.get("order_id")
                or det.get("cart_id")
                or det.get("mandate_id")
                or det.get("hitl_id")
                or e.get("event_id")
                or "system"
            )
            reason = str(
                det.get("reason")
                or (", ".join(det.get("blocked_rules") or []) if det.get("blocked_rules") else "")
                or e.get("decision")
                or ""
            )
            out.append(
                AuditEntry(
                    id=int(e.get("seq") or idx),
                    at=at,
                    actor=str(e.get("actor") or "policy"),
                    action=str(e.get("action") or "evaluate"),
                    subject=subject,
                    reason=reason,
                    details=str(det) if det else None,
                )
            )
        return out


orchestrator = PolicyOrchestrator()
router = APIRouter(tags=["policy"])


@router.post("/policy/evaluate-and-execute")
async def policy_evaluate_and_execute(req: PolicyEvaluateRequest) -> dict[str, Any]:
    return await orchestrator.evaluate_and_execute(req)


@router.post("/policy/hitl/{hitl_id}/approve-and-execute")
async def policy_hitl_approve_and_execute(
    hitl_id: str, req: PolicyHITLApproveRequest
) -> dict[str, Any]:
    return await orchestrator.approve_hitl_and_execute(hitl_id, req)


@router.post("/policy/evaluate-and-execute-refund")
async def policy_evaluate_and_execute_refund(req: PolicyRefundRequest) -> dict[str, Any]:
    return await orchestrator.evaluate_and_execute_refund(req)
