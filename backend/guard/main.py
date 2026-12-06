from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from guard.config import settings
from guard.firewall import GuardFirewall
from guard.models import (
    CreateApproverRequest,
    UpdateMandateRequest,
    AP2Mandate,
    CreateMandateRequest,
    FXQuote,
    GuardLLMInspectRequest,
    GuardLLMVerdict,
    HITLDecisionRequest,
    LLMConfigRequest,
    PaymentAuthorizeRequest,
    PaymentAuthorizeResponse,
    RefundAuthorizeRequest,
    RefundAuthorizeResponse,
    VerifyPaymentTokenRequest,
    VerifyRefundTokenRequest,
    VoiceIntentProof,
    VoiceIntentSignRequest,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

STATIC_UI = Path(__file__).resolve().parent / "static" / "index.html"
firewall = GuardFirewall()

app = FastAPI(
    title="1nabiji Guard (Agent Firewall) + OpenAI Guard LLM",
    description=(
        "Independent deterministic Agent Firewall with Ed25519 AP2 Mandates, "
        "live NBG GEL/USD FX feed, canonical Merchant verification, OpenAI SDK "
        "Guard LLM prompt-injection firewall, blast-radius refund limits, and "
        "SQLite append-only SHA-256 hash-chain Audit Log."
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
    chain = firewall.db.verify_audit_chain()
    return {
        "ok": True,
        "service": "guard",
        "merchant_base_url": firewall.merchant.base_url,
        "llm_configured": firewall.llm.has_valid_key,
        "llm_model": firewall.llm.model,
        "llm_base_url": firewall.llm.base_url or "https://api.openai.com/v1",
        "audit_chain": chain,
        "public_keys": firewall.public_keys(),
    }


@app.get("/ui", include_in_schema=False)
async def guard_ui() -> FileResponse:
    return FileResponse(STATIC_UI)


@app.get("/")
async def root() -> dict[str, Any]:
    return {
        "service": "1nabiji Guard (Agent Firewall)",
        "endpoints": {
            "ui": "/ui",
            "health": "/health",
            "keys": "GET /guard/keys",
            "fx": "GET /guard/fx",
            "create_mandate": "POST /guard/mandates",
            "sign_voice_intent": "POST /guard/voice-intent/sign",
            "authorize_payment": "POST /guard/authorize/payment",
            "hitl_decide": "POST /guard/hitl/{hitl_id}/decide",
            "verify_payment_token": "POST /guard/tokens/payment/verify",
            "authorize_refund": "POST /guard/authorize/refund",
            "verify_refund_token": "POST /guard/tokens/refund/verify",
            "llm_inspect": "POST /guard/llm/inspect",
            "llm_config": "POST /guard/llm/config",
            "audit": "GET /guard/audit",
        },
    }


@app.get("/guard/keys")
async def get_keys() -> dict[str, str]:
    return firewall.public_keys()


@app.get("/guard/fx", response_model=FXQuote)
async def get_fx(ttl_sec: int = Query(default=300, ge=30, le=3600)) -> FXQuote:
    return await firewall.fx.get_quote(ttl_sec=ttl_sec)


@app.post("/guard/mandates", response_model=AP2Mandate)
async def create_mandate(req: CreateMandateRequest) -> AP2Mandate:
    return firewall.create_mandate(req)


@app.get("/guard/usage")
async def mandate_usage(mandate_id: str = Query(..., min_length=3)) -> dict[str, Any]:
    """What this mandate has actually spent today, as the guard counts it.

    The same row the limits are enforced from: a client that adds up payments
    itself can disagree with the rule that refuses the next one, and the family
    then reads two different numbers for one day.
    """
    orders, spent = firewall.db.get_daily_usage(mandate_id)
    return {"mandate_id": mandate_id, "orders_count": orders, "spent_gel": round(spent, 2)}


@app.get("/guard/mandates", response_model=list[AP2Mandate])
async def list_mandates(limit: int = Query(default=50, ge=1, le=500)) -> list[AP2Mandate]:
    """Newest first. The dashboard uses this to recover the active mandate when
    the browser has no id cached (cleared storage, new device)."""
    return firewall.list_mandates(limit=limit)


@app.patch("/guard/mandates/{mandate_id}", response_model=AP2Mandate)
async def update_mandate(mandate_id: str, req: UpdateMandateRequest) -> AP2Mandate:
    """Patch limits/categories/merchants in place and re-sign."""
    try:
        return firewall.update_mandate(mandate_id, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/guard/mandates/{mandate_id}", response_model=AP2Mandate)
async def get_mandate(mandate_id: str) -> AP2Mandate:
    m = firewall.get_mandate(mandate_id)
    if not m:
        raise HTTPException(status_code=404, detail=f"Mandate '{mandate_id}' not found")
    return m


@app.post("/guard/approvers")
async def enrol_approver(req: CreateApproverRequest) -> dict[str, Any]:
    """Enrol a phone to approve: the family's fingerprint, by public key.

    Only the public half arrives; the private half stays in the phone's Keystore
    behind its biometric prompt, and every approval is a signature this guard
    checks against it.
    """
    return firewall.enrol_approver(req)


@app.get("/guard/approvers")
async def list_approvers(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    return {"approvers": firewall.list_approvers(limit=limit)}


@app.delete("/guard/approvers/{approver_id}")
async def remove_approver(approver_id: str) -> dict[str, Any]:
    if not firewall.remove_approver(approver_id):
        raise HTTPException(status_code=404, detail=f"Approver '{approver_id}' not found")
    return {"removed": approver_id}


@app.post("/guard/voice-intent/sign", response_model=VoiceIntentProof)
async def sign_voice_intent(req: VoiceIntentSignRequest) -> VoiceIntentProof:
    return firewall.sign_voice_intent(req)


@app.post("/guard/authorize/payment", response_model=PaymentAuthorizeResponse)
async def authorize_payment(req: PaymentAuthorizeRequest) -> PaymentAuthorizeResponse:
    return await firewall.authorize_payment(req)


@app.get("/guard/hitl")
async def list_hitl(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    return {"requests": firewall.db.list_hitl_requests(status=status, limit=limit)}


@app.post("/guard/hitl/{hitl_id}/decide", response_model=PaymentAuthorizeResponse)
async def decide_hitl(
    hitl_id: str, req: HITLDecisionRequest
) -> PaymentAuthorizeResponse:
    try:
        return await firewall.decide_hitl(hitl_id, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/guard/tokens/payment/verify")
async def verify_payment_token(req: VerifyPaymentTokenRequest) -> dict[str, Any]:
    valid, reason = firewall.verify_payment_token(req)
    return {"valid": valid, "reason": reason, "token_id": req.payment_token.token_id}


@app.post("/guard/authorize/refund", response_model=RefundAuthorizeResponse)
async def authorize_refund(req: RefundAuthorizeRequest) -> RefundAuthorizeResponse:
    return await firewall.authorize_refund(req)


@app.post("/guard/tokens/refund/verify")
async def verify_refund_token(req: VerifyRefundTokenRequest) -> dict[str, Any]:
    valid, reason = firewall.verify_refund_token(req)
    return {"valid": valid, "reason": reason, "token_id": req.refund_token.token_id}


@app.post("/guard/llm/inspect", response_model=GuardLLMVerdict)
async def llm_inspect(req: GuardLLMInspectRequest) -> GuardLLMVerdict:
    return await firewall.llm.inspect(req)


@app.post("/guard/llm/config")
async def configure_llm(req: LLMConfigRequest) -> dict[str, Any]:
    firewall.llm.configure(
        api_key=req.api_key, base_url=req.base_url, model=req.model
    )
    return {
        "ok": True,
        "llm_configured": firewall.llm.has_valid_key,
        "model": firewall.llm.model,
        "base_url": firewall.llm.base_url or "https://api.openai.com/v1",
    }


@app.get("/guard/audit")
async def get_audit(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
    chain = firewall.db.verify_audit_chain()
    entries = firewall.db.list_audit_entries(limit=limit)
    blocked_attacks = [e for e in entries if e["decision"] == "BLOCKED"]
    return {
        "chain": chain,
        "blocked_count": len(blocked_attacks),
        "blocked_attacks": blocked_attacks,
        "entries": entries,
    }


if __name__ == "__main__":
    uvicorn.run(
        "guard.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )
