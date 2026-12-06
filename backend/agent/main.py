from __future__ import annotations

import logging
import uuid
from typing import Any

import uvicorn
from fastapi import APIRouter, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from agent.config import resolve_llm_profile, settings
from agent.models import (
    AgentChatRequest,
    AgentChatResponse,
    AgentLLMConfigRequest,
    SessionHistoryResponse,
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


async def _fetch_order_proof_of_delivery(order_id: str) -> dict[str, Any] | None:
    if not order_id:
        return None
    try:
        order_data = await planner.clients.get_order_status(order_id)
        pod = order_data.get("proof_of_delivery")
        return pod if isinstance(pod, dict) else None
    except Exception:
        return None


@router.get("/agent/health")
async def agent_health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "agent_stage5",
        "llm_profile": planner.llm_profile,
        "llm_configured": planner.has_valid_key,
        "llm_model": planner.model,
        "llm_base_url": planner.base_url or "https://api.openai.com/v1",
        "vision_model": vision_inspector.model,
        "stt_model": speech_client.model,
        "langgraph_enabled": True,
        "mcp_transport": "POST /mcp (JSON-RPC 2.0)",
        "merchant_base_url": planner.clients.merchant_base_url,
        "policy_base_url": planner.clients.policy_base_url,
    }


@router.post("/agent/llm/config")
async def agent_configure_llm(req: AgentLLMConfigRequest) -> dict[str, Any]:
    """1-line runtime switch between 'cloud' (Groq/Gemini/OpenAI) and 'local_qwen3' (Qwen3 27B)."""
    resolved = resolve_llm_profile(
        req.profile or planner.llm_profile,
        api_key=req.api_key,
        base_url=req.base_url,
        model=req.model,
    )
    planner.configure_llm(
        llm_profile=resolved["llm_profile"],
        api_key=resolved["openai_api_key"],
        base_url=resolved["openai_base_url"],
        model=resolved["llm_model"],
    )
    vision_inspector.configure_llm(
        api_key=resolved["openai_api_key"],
        base_url=resolved["openai_base_url"],
        model=resolved["vision_model"],
    )
    return {
        "ok": True,
        "llm_profile": planner.llm_profile,
        "llm_model": planner.model,
        "vision_model": vision_inspector.model,
        "base_url": planner.base_url,
        "llm_configured": planner.has_valid_key,
    }


@router.post("/agent/chat", response_model=AgentChatResponse)
async def agent_chat(req: AgentChatRequest) -> AgentChatResponse:
    return await planner.chat(req)


@router.post("/agent/chat/stream")
async def agent_chat_stream(req: AgentChatRequest) -> StreamingResponse:
    """Same turn as `/agent/chat`, streamed as server-sent events.

    The parent UI calls `/agent/*` (this router), not the `/api/agent/*`
    contract facades, so the stream lives here too — otherwise the endpoint
    exists and the chat page still waits in silence.
    """
    from agent.stream import turn_events

    return StreamingResponse(
        turn_events(planner, req),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # Caddy/nginx must not buffer the stages
        },
    )


@router.get("/agent/sessions/{session_id}")
async def agent_get_session(session_id: str) -> dict[str, Any]:
    st = planner.sessions.get(session_id) or planner._hydrate_session_from_db(session_id)
    if not st:
        return {"session_id": session_id, "exists": False}
    hist = planner.db.get_session_history(session_id, limit=1)
    return {
        "session_id": st.session_id,
        "exists": True,
        "channel": st.channel,
        "caller_phone": st.caller_phone,
        "user_id": st.user_id,
        "language": st.language,
        "mandate_id": st.mandate_id,
        "delivery_address": st.delivery_address,
        "preferred_merchant": st.preferred_merchant,
        "pending_basket": st.pending_basket.model_dump() if st.pending_basket else None,
        "last_order_id": st.last_order_id,
        "safe_products_cached": len(st.last_safe_products),
        "message_count": hist.session.message_count if hist.session else 0,
        "updated_at": hist.session.updated_at if hist.session else None,
    }


@router.get("/agent/history")
async def agent_list_history(
    limit: int = 30,
    offset: int = 0,
    channel: str | None = None,
    caller_phone: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    sessions = planner.db.list_sessions(
        limit=limit,
        offset=offset,
        channel=channel,
        caller_phone=caller_phone,
        user_id=user_id,
    )
    return {"sessions": [s.model_dump() for s in sessions]}


@router.get("/agent/history/{session_id}", response_model=SessionHistoryResponse)
async def agent_get_session_history(
    session_id: str, limit: int = 200
) -> SessionHistoryResponse:
    return planner.db.get_session_history(session_id, limit=limit)


@router.post("/agent/history/{session_id}/end")
async def agent_end_session(session_id: str) -> dict[str, Any]:
    planner.db.end_session(session_id)
    return {"ok": True, "session_id": session_id, "ended": True}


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
    pod = await _fetch_order_proof_of_delivery(req.order_id)
    verdict = await vision_inspector.inspect_defect(
        image_base64=req.image_base64,
        image_mime=req.image_mime,
        requested_refund_gel=req.requested_refund_gel,
        user_note=req.user_note,
        proof_of_delivery=pod,
    )
    return verdict.model_dump()


@router.post("/agent/refund", response_model=VisionRefundResponse)
async def agent_vision_refund(req: VisionDefectRequest) -> VisionRefundResponse:
    """Inspect uploaded or courier proof-of-delivery photo via Vision LLM, then route through Policy/Guard."""
    pod = await _fetch_order_proof_of_delivery(req.order_id)
    verdict = await vision_inspector.inspect_defect(
        image_base64=req.image_base64,
        image_mime=req.image_mime,
        requested_refund_gel=req.requested_refund_gel,
        user_note=req.user_note,
        proof_of_delivery=pod,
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
    title="1nabiji Stage 5 Shopping Agent (Dual-LLM Quarantine in LangGraph + Vision + Whisper STT)",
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
