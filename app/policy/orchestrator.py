from __future__ import annotations

import uuid
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from guard import main as guard_main
from payment import main as payment_main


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
    biometric_verified: bool = False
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


class PolicyOrchestrator:
    """Implements PRD §2 & §4 `evaluate_and_execute(intent)` bridging Guard -> Payment."""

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

    def _guard_client(self) -> httpx.AsyncClient:
        kw: dict[str, Any] = {"base_url": self.guard_base_url, "timeout": 12.0}
        if self.guard_transport is not None:
            kw["transport"] = self.guard_transport
        else:
            kw["transport"] = httpx.ASGITransport(app=guard_main.app)
        return httpx.AsyncClient(**kw)

    def _payment_client(self) -> httpx.AsyncClient:
        kw: dict[str, Any] = {"base_url": self.payment_base_url, "timeout": 20.0}
        if self.payment_transport is not None:
            kw["transport"] = self.payment_transport
        else:
            kw["transport"] = httpx.ASGITransport(app=payment_main.app)
        return httpx.AsyncClient(**kw)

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
        if decision != "APPROVED" or not guard_data.get("payment_token"):
            return {
                "decision": decision,
                "reason": guard_data.get("reason"),
                "hitl_request_id": guard_data.get("hitl_request_id"),
                "guard_response": guard_data,
                "payment": None,
            }

        idem = req.idempotency_key or f"pol_{uuid.uuid4().hex[:12]}"
        pay_payload = {
            "payment_token": guard_data["payment_token"],
            "idempotency_key": idem,
            "rec_id": req.rec_id,
            "simulate_bank_error": req.simulate_bank_error,
            "checkout_mode": req.checkout_mode,
            "sync_merchant_checkout": req.sync_merchant_checkout,
        }
        async with self._payment_client() as p_client:
            p_resp = await p_client.post("/payment/pay", json=pay_payload)
            p_resp.raise_for_status()
            pay_data = p_resp.json()

        return {
            "decision": "APPROVED",
            "reason": guard_data.get("reason"),
            "guard_response": guard_data,
            "payment": pay_data,
        }

    async def approve_hitl_and_execute(
        self, hitl_id: str, req: PolicyHITLApproveRequest
    ) -> dict[str, Any]:
        note = req.note or ""
        if req.biometric_verified and "biometric" not in note.lower():
            note = (f"{note} [Telegram Biometry Verified]").strip()

        async with self._guard_client() as g_client:
            g_resp = await g_client.post(
                f"/guard/hitl/{hitl_id}/decide",
                json={
                    "approve": req.approve,
                    "decided_by": req.decided_by,
                    "note": note,
                },
            )
            if g_resp.status_code == 404:
                raise HTTPException(status_code=404, detail=f"HITL '{hitl_id}' not found")
            if g_resp.status_code == 400:
                raise HTTPException(status_code=400, detail=g_resp.json().get("detail", "Invalid HITL state"))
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
        async with self._payment_client() as p_client:
            p_resp = await p_client.post(
                "/payment/pay",
                json={
                    "payment_token": guard_data["payment_token"],
                    "idempotency_key": idem,
                    "checkout_mode": req.checkout_mode,
                    "sync_merchant_checkout": req.sync_merchant_checkout,
                },
            )
            p_resp.raise_for_status()
            pay_data = p_resp.json()

        return {
            "decision": "APPROVED",
            "reason": guard_data.get("reason"),
            "biometric_verified": req.biometric_verified,
            "guard_response": guard_data,
            "payment": pay_data,
        }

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
        async with self._payment_client() as p_client:
            p_resp = await p_client.post(
                "/payment/refund",
                json={
                    "refund_token": guard_data["refund_token"],
                    "idempotency_key": idem,
                    "original_pay_id": req.pay_id,
                    "amount_gel": req.requested_refund_gel,
                    "reason": req.defect_reason,
                },
            )
            p_resp.raise_for_status()
            refund_data = p_resp.json()

        return {
            "decision": "APPROVED",
            "reason": guard_data.get("reason"),
            "guard_response": guard_data,
            "refund": refund_data,
        }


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
