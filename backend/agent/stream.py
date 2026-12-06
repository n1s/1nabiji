"""Server-sent progress for one chat turn.

Why: a shopping turn takes ~5s and a confirmation ~2s, and in a *voice* UI
silence has no spinner to explain it. A parent says „ერთი პური მინდა", hears
nothing for five seconds, and repeats themselves into the microphone.

The first thing this module buys is therefore not the final answer arriving
faster — it is an immediate, audible acknowledgement that the turn was heard,
followed by a short line at each graph node so the pause has a shape:

    event: stage   {"stage": "heard",  "say": "ერთი პური, კარგი…"}
    event: stage   {"stage": "search", "say": "ვეძებ მაღაზიებში…"}
    event: stage   {"stage": "cart",   "say": "კალათა მზადაა."}
    event: reply   {<the full AgentChatResponse>}

Everything is a *status* event except the last, so a client can speak the
`say` fields and still rely on `reply` for the authoritative basket, cart_id
and payment status. Nothing here decides anything: the Guard remains the only
authority on whether money moves.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from agent.models import AgentChatRequest, AgentChatResponse

logger = logging.getLogger("1nabiji.agent.stream")

# What to say while the graph works, per language. Deliberately short: these are
# spoken, so a sentence that takes longer to say than the work it describes is
# worse than silence. `None` means "say nothing for this stage".
_STAGE_LINES: dict[str, dict[str, str]] = {
    "heard": {
        "ka": "კარგი, მოვისმინე.",
        "en": "Okay, I heard you.",
        "ru": "Хорошо, я вас слышу.",
    },
    "search": {
        "ka": "ვეძებ მაღაზიებში.",
        "en": "Searching the shops.",
        "ru": "Ищу в магазинах.",
    },
    "cart": {
        "ka": "კალათა მზადაა.",
        "en": "Your basket is ready.",
        "ru": "Корзина готова.",
    },
}

# Which graph node corresponds to which spoken stage.
_NODE_STAGE = {
    "fetch_and_quarantine": "heard",
    "planner_reason": "cart",
    "policy_submit": None,  # payment is already under way; do not talk over it
}


def _lang(req: AgentChatRequest) -> str:
    lang = (req.language or "auto").strip().lower()
    return lang if lang in ("ka", "en", "ru") else "ka"


def _line(stage: str, lang: str) -> str | None:
    lines = _STAGE_LINES.get(stage) or {}
    return lines.get(lang) or lines.get("ka")


def sse(event: str, payload: dict[str, Any]) -> str:
    """One SSE frame. `ensure_ascii=False` keeps Georgian readable on the wire."""
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def stage_event(stage: str, lang: str, **extra: Any) -> str:
    return sse("stage", {"stage": stage, "say": _line(stage, lang), **extra})


def reply_event(resp: AgentChatResponse) -> str:
    return sse("reply", resp.model_dump(mode="json"))


def error_event(message: str) -> str:
    return sse("error", {"error": message})


def node_stage(node: str) -> str | None:
    return _NODE_STAGE.get(node)


async def turn_events(planner: Any, req: AgentChatRequest) -> AsyncIterator[str]:
    """Run one turn, emitting progress as it happens and the reply last.

    Streaming the graph with `astream` rather than `ainvoke` is what makes the
    intermediate stages real: each node yields as it completes, so the client
    hears „ვეძებ მაღაზიებში" while the comparison is still running instead of
    after it has finished.
    """
    lang = _lang(req)

    # Say something before the first await: the user pressed send, and the
    # silence starts now, not when the graph reaches its first node.
    yield stage_event("heard", lang)

    try:
        st = planner._get_session(req.session_id, req)
    except Exception as exc:  # noqa: BLE001 - a bad session must not kill the stream
        logger.warning("stream: session setup failed: %s", exc)
        st = None

    if st is None:
        # Fall back to the blocking path; correctness beats progress reporting.
        resp = await planner.chat(req)
        yield reply_event(resp)
        return

    emitted: set[str] = set()
    final: AgentChatResponse | None = None
    try:
        async for step in planner.stream_turn(req, st):
            node = step.get("node")
            resp = step.get("response")
            if resp is not None:
                final = resp
                continue
            stage = node_stage(str(node)) if node else None
            if stage and stage not in emitted and stage != "heard":
                emitted.add(stage)
                yield stage_event(stage, lang)
    except Exception as exc:  # noqa: BLE001 - report, never hang the client
        logger.exception("stream: turn failed")
        yield error_event(f"{type(exc).__name__}: {exc}")
        return

    if final is None:
        # The graph produced no response object (deterministic fallback path).
        final = await planner.chat(req)
    yield reply_event(final)
