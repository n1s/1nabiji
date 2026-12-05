from __future__ import annotations

import logging
import uuid
from typing import Any

import uvicorn
from fastapi import APIRouter, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from agent.config import settings
from agent.models import (
    AgentChatRequest,
    AgentChatResponse,
    TranscribeResponse,
    VisionDefectRequest,
    VisionRefundResponse,
)
from agent.planner import ShoppingPlannerAgent
from agent.vision import VisionDefectInspector
from agent.voice import GroqSpeechClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

planner = ShoppingPlannerAgent()
vision_inspector = VisionDefectInspector()
speech_client = GroqSpeechClient()

router = APIRouter(tags=["agent"])


@router.get("/agent/health")
async def agent_health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "agent_stage5",
        "llm_configured": planner.has_valid_key,
        "llm_model": planner.model,
        "vision_model": vision_inspector.model,
        "stt_model": speech_client.model,
        "merchant_base_url": planner.clients.merchant_base_url,
        "policy_base_url": planner.clients.policy_base_url,
    }


@router.post("/agent/chat", response_model=AgentChatResponse)
async def agent_chat(req: AgentChatRequest) -> AgentChatResponse:
    return await planner.chat(req)


@router.get("/agent/sessions/{session_id}")
async def agent_get_session(session_id: str) -> dict[str, Any]:
    st = planner.sessions.get(session_id)
    if not st:
        return {"session_id": session_id, "exists": False}
    return {
        "session_id": st.session_id,
        "exists": True,
        "mandate_id": st.mandate_id,
        "delivery_address": st.delivery_address,
        "pending_basket": st.pending_basket.model_dump() if st.pending_basket else None,
        "last_order_id": st.last_order_id,
        "safe_products_cached": len(st.last_safe_products),
    }


@router.post("/agent/stt", response_model=TranscribeResponse)
async def agent_transcribe(
    file: UploadFile = File(...),
    language: str = Form("ka"),
) -> TranscribeResponse:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty audio upload")
    try:
        return await speech_client.transcribe(
            audio_bytes=raw,
            filename=file.filename or "voice.webm",
            content_type=file.content_type or "audio/webm",
            language=language,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Whisper STT error: {exc}") from exc


@router.post("/agent/vision/inspect")
async def agent_vision_inspect(req: VisionDefectRequest) -> dict[str, Any]:
    verdict = await vision_inspector.inspect_defect(
        image_base64=req.image_base64,
        image_mime=req.image_mime,
        requested_refund_gel=req.requested_refund_gel,
        user_note=req.user_note,
    )
    return verdict.model_dump()


@router.post("/agent/refund", response_model=VisionRefundResponse)
async def agent_vision_refund(req: VisionDefectRequest) -> VisionRefundResponse:
    """Analyze defect photo via Vision LLM, then route through Policy/Guard (never Payment directly)."""
    verdict = await vision_inspector.inspect_defect(
        image_base64=req.image_base64,
        image_mime=req.image_mime,
        requested_refund_gel=req.requested_refund_gel,
        user_note=req.user_note,
    )
    policy_res = await planner.clients.evaluate_and_execute_refund(
        {
            "mandate_id": req.mandate_id,
            "order_id": req.order_id,
            "pay_id": req.pay_id,
            "item_id": req.item_id,
            "item_price_gel": req.item_price_gel,
            "requested_refund_gel": req.requested_refund_gel,
            "defect_reason": req.user_note or verdict.summary_en or "Defect reported",
            "photo_base64": req.image_base64,
            "photo_sha256": verdict.photo_sha256,
            "vision_verdict": verdict.model_dump(),
            "idempotency_key": f"vref_{uuid.uuid4().hex[:12]}",
            "execute_refund": req.execute_refund,
        }
    )
    guard_resp = policy_res.get("guard_response") or policy_res
    return VisionRefundResponse(
        vision_verdict=verdict,
        policy_decision=str(policy_res.get("decision") or guard_resp.get("decision") or "BLOCKED"),
        reason=str(policy_res.get("reason") or guard_resp.get("reason") or ""),
        blocked_rules=list(guard_resp.get("blocked_rules") or []),
        refund_result=policy_res.get("refund"),
        dispute_dossier=guard_resp.get("dispute_dossier"),
        audit_hash=guard_resp.get("audit_hash"),
    )


app = FastAPI(
    title="ZariCart Stage 5 Shopping Agent (Dual-LLM Quarantine + Vision + Whisper STT)",
    version="1.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)


@app.get("/health")
async def root_health() -> dict[str, Any]:
    return await agent_health()


if __name__ == "__main__":
    uvicorn.run("agent.main:app", host=settings.host, port=settings.port, reload=False)
