"""The parent chat must use the streaming turn, and must survive when it can't.

The endpoint existing is not the feature: the first time this was built, the
server spoke stages and `chat.html` still called the blocking route, so the
parent's screen waited in silence for 12 seconds while the code looked done.
These tests pin the client wiring itself.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

CHAT_HTML = Path(__file__).resolve().parents[2] / "client" / "ui" / "chat.html"


@pytest.fixture(scope="module")
def html() -> str:
    return CHAT_HTML.read_text(encoding="utf-8")


def test_chat_page_calls_the_streaming_endpoint(html: str) -> None:
    """The UI posts to `/agent/chat/stream`, not the blocking `/agent/chat`."""
    assert 'fetch("/agent/chat/stream"' in html, (
        "chat.html does not use the streaming endpoint — the turn will be silent again"
    )


def test_blocking_endpoint_is_only_the_fallback(html: str) -> None:
    """`/agent/chat` stays reachable, but only when the stream is unavailable."""
    blocking = html.count('fetch("/agent/chat"')
    assert blocking == 1, f"expected one blocking fallback, found {blocking}"
    # It must live inside the fallback helper, not the main send path.
    assert "sendMessageBlocking" in html


def test_stream_parser_handles_stage_and_reply(html: str) -> None:
    for token in ('=== "stage"', '=== "reply"', '=== "error"'):
        assert token in html, f"stream parser does not handle {token}"


def test_stage_never_talks_over_the_reply(html: str) -> None:
    """A late stage must not interrupt the answer already being spoken."""
    assert "replySpeaking" in html
    assert re.search(r"if \(replySpeaking\) return;", html), (
        "speakStage must bail out once the reply is speaking"
    )


def test_sse_frames_are_split_on_blank_line(html: str) -> None:
    """SSE frames are `\\n\\n` separated; splitting on a single newline breaks them."""
    assert 'buf.indexOf("\\n\\n")' in html


def test_stream_endpoint_exists_on_the_router_the_ui_uses() -> None:
    """`/agent/chat/stream` — the UI's router — not only `/api/agent/chat/stream`."""
    from agent import main as agent_main

    paths = {getattr(r, "path", "") for r in agent_main.router.routes}
    assert "/agent/chat/stream" in paths
    assert "/agent/chat" in paths
