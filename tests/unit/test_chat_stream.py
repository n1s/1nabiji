"""The chat turn must say something before it has finished thinking.

A shopping turn takes seconds. In a voice UI that silence has no spinner to
explain it, so the parent repeats themselves into the microphone. These tests
pin the two properties that matter: an immediate first event, and a final
`reply` that is exactly what `/chat` would have returned.
"""

from __future__ import annotations

import json

import pytest

from agent.models import AgentChatRequest
from agent.stream import (
    _line,
    error_event,
    node_stage,
    reply_event,
    sse,
    stage_event,
)


def _parse(frame: str) -> tuple[str, dict]:
    """Split one SSE frame into (event, payload)."""
    lines = [ln for ln in frame.strip().splitlines() if ln.strip()]
    event = next(ln.split(":", 1)[1].strip() for ln in lines if ln.startswith("event:"))
    data = next(ln.split(":", 1)[1].strip() for ln in lines if ln.startswith("data:"))
    return event, json.loads(data)


def test_frames_are_well_formed_sse() -> None:
    event, payload = _parse(stage_event("heard", "ka"))
    assert event == "stage"
    assert payload["stage"] == "heard"
    assert payload["say"] == "კარგი, მოვისმინე."


def test_georgian_is_not_escaped_on_the_wire() -> None:
    """Readable Georgian in the payload; `\\u10d9` soup is unreadable in a log."""
    assert "კარგი" in sse("stage", {"say": "კარგი"})


def test_every_stage_has_a_line_in_every_language() -> None:
    for stage in ("heard", "search", "cart"):
        for lang in ("ka", "en", "ru"):
            assert _line(stage, lang), f"missing {stage}/{lang}"


def test_unknown_stage_is_silent_not_a_crash() -> None:
    assert _line("does-not-exist", "ka") is None


def test_graph_nodes_map_to_spoken_stages() -> None:
    assert node_stage("fetch_and_quarantine") == "heard"
    assert node_stage("planner_reason") == "cart"
    # Payment must not be talked over: the reply follows immediately.
    assert node_stage("policy_submit") is None
    assert node_stage("some_new_node") is None


def test_reply_event_carries_the_full_contract_body() -> None:
    from agent.models import AgentChatResponse

    resp = AgentChatResponse(
        session_id="s1", language="ka", reply_ka="დიახ", reply_en="Yes"
    )
    event, payload = _parse(reply_event(resp))
    assert event == "reply"
    # Same shape as POST /api/agent/chat, so a client can reuse one parser.
    for field in ("session_id", "reply_ka", "basket", "policy_decision", "payment_status"):
        assert field in payload


def test_error_event_is_reported_not_swallowed() -> None:
    event, payload = _parse(error_event("boom"))
    assert event == "error"
    assert payload["error"] == "boom"


@pytest.mark.anyio
async def test_first_event_arrives_before_the_turn_completes() -> None:
    """The whole point: acknowledgement must not wait for the graph."""
    from agent.stream import turn_events

    class _SlowPlanner:
        """A planner whose turn never finishes — only the first event matters."""

        def _get_session(self, session_id, req):
            return object()

        async def stream_turn(self, req, st):
            import asyncio

            await asyncio.sleep(3600)
            yield {}  # pragma: no cover

    req = AgentChatRequest(session_id="s", message="ერთი პური მინდა", language="ka")
    agen = turn_events(_SlowPlanner(), req)

    import asyncio

    first = await asyncio.wait_for(agen.__anext__(), timeout=1.0)
    event, payload = _parse(first)
    assert event == "stage"
    assert payload["stage"] == "heard"
    await agen.aclose()
