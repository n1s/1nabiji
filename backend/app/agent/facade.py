from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from agent import main as agent_main
from agent.stream import turn_events
from agent.models import (
    AgentChatRequest,
    AgentChatResponse,
    AgentLLMConfigRequest,
    SessionHistoryResponse,
    VisionDefectRequest,
    VisionRefundResponse,
)

# HARD INVARIANT: app.agent NEVER imports `payment` or `app.payment`.
contract_router = APIRouter(prefix="/api/agent", tags=["agent-contract"])


@contract_router.get("/health")
async def facade_health() -> dict[str, Any]:
    return await agent_main.agent_health()


@contract_router.post("/chat", response_model=AgentChatResponse)
async def facade_chat(req: AgentChatRequest) -> AgentChatResponse:
    return await agent_main.agent_chat(req)


@contract_router.post("/chat/stream")
async def facade_chat_stream(req: AgentChatRequest) -> StreamingResponse:
    """Same turn as `/chat`, streamed as server-sent events.

    Emits a `stage` event as each graph node completes so the client has
    something to say during the ~5s a shopping turn takes, then one `reply`
    event carrying exactly the body `/chat` would have returned. `/chat` stays
    the contract of record; this endpoint adds progress, not semantics.
    """
    return StreamingResponse(
        turn_events(agent_main.planner, req),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # Caddy/nginx must not buffer the stages
        },
    )


@contract_router.get("/sessions/{session_id}")
async def facade_get_session(session_id: str) -> dict[str, Any]:
    return await agent_main.agent_get_session(session_id)


@contract_router.get("/history")
async def facade_list_history(
    limit: int = 30,
    offset: int = 0,
    channel: str | None = None,
    caller_phone: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    return await agent_main.agent_list_history(
        limit=limit,
        offset=offset,
        channel=channel,
        caller_phone=caller_phone,
        user_id=user_id,
    )


@contract_router.get("/history/{session_id}", response_model=SessionHistoryResponse)
async def facade_get_session_history(
    session_id: str, limit: int = 200
) -> SessionHistoryResponse:
    return await agent_main.agent_get_session_history(session_id, limit=limit)


@contract_router.post("/refund", response_model=VisionRefundResponse)
async def facade_refund(req: VisionDefectRequest) -> VisionRefundResponse:
    return await agent_main.agent_vision_refund(req)


@contract_router.post("/llm/config")
async def facade_llm_config(req: AgentLLMConfigRequest) -> dict[str, Any]:
    return await agent_main.agent_configure_llm(req)
