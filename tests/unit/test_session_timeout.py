"""A purchase session that starts and never completes is abandoned after its window.

The failure this guards: a shopper builds a cart, walks away, and comes back later
to confirm it — at prices that have since moved, against a basket the shop may no
longer hold. The session ends and the pending cart is dropped instead.
"""

from __future__ import annotations

import contextlib
import pathlib
from datetime import datetime, timedelta, timezone

import pytest

from agent.storage import AgentHistoryDatabase


def _db(tmp_path: pathlib.Path) -> AgentHistoryDatabase:
    return AgentHistoryDatabase(tmp_path / "sessions.db")


def _seed(db: AgentHistoryDatabase, sid: str, idle_minutes: float) -> None:
    db.ensure_session(
        session_id=sid,
        channel="web_chat",
        caller_phone=None,
        user_id="u",
        mandate_id=None,
        language="en",
        delivery_address="addr",
    )
    when = (datetime.now(timezone.utc) - timedelta(minutes=idle_minutes)).isoformat()
    with db._lock, contextlib.closing(db._connect()) as conn, conn:
        conn.execute(
            "UPDATE sessions SET updated_at = ?, pending_basket_json = ?, "
            "active_specs_json = ? WHERE session_id = ?",
            (when, '{"cart_id": "c1"}', '[{"query": "bread"}]', sid),
        )


def test_stalled_session_is_ended_and_cart_dropped(tmp_path: pathlib.Path) -> None:
    db = _db(tmp_path)
    _seed(db, "stalled", idle_minutes=4)
    assert db.expire_stale_session("stalled", timeout_min=3) is True
    row = db.load_session_row("stalled")
    assert row is not None
    assert row["ended_at"] is not None
    assert row["pending_basket_json"] is None
    assert row["active_specs_json"] == "[]"


def test_fresh_session_is_left_alone(tmp_path: pathlib.Path) -> None:
    db = _db(tmp_path)
    _seed(db, "fresh", idle_minutes=1)
    assert db.expire_stale_session("fresh", timeout_min=3) is False
    row = db.load_session_row("fresh")
    assert row is not None
    assert row["ended_at"] is None
    assert row["pending_basket_json"] is not None


@pytest.mark.parametrize("idle,timeout,expect", [(3.5, 3, True), (2.5, 3, False), (10, 0, False)])
def test_boundary_and_disabled(
    tmp_path: pathlib.Path, idle: float, timeout: float, expect: bool
) -> None:
    db = _db(tmp_path)
    sid = f"s_{idle}_{timeout}"
    _seed(db, sid, idle_minutes=idle)
    assert db.expire_stale_session(sid, timeout_min=timeout) is expect


def test_expiry_is_idempotent(tmp_path: pathlib.Path) -> None:
    db = _db(tmp_path)
    _seed(db, "twice", idle_minutes=5)
    assert db.expire_stale_session("twice", timeout_min=3) is True
    assert db.expire_stale_session("twice", timeout_min=3) is False


def test_unknown_session_is_harmless(tmp_path: pathlib.Path) -> None:
    db = _db(tmp_path)
    assert db.expire_stale_session("does_not_exist", timeout_min=3) is False


def test_history_rows_survive_expiry(tmp_path: pathlib.Path) -> None:
    """Expiry drops the cart, not the audit trail."""
    db = _db(tmp_path)
    _seed(db, "audit", idle_minutes=5)
    # append_message touches updated_at, so the session is backdated afterwards:
    # the point of the test is that expiry leaves history readable.
    db.append_message(session_id="audit", role="user", text="I want bread")
    when = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with db._lock, contextlib.closing(db._connect()) as conn, conn:
        conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE session_id = ?", (when, "audit")
        )
    assert db.expire_stale_session("audit", timeout_min=3) is True
    hist = db.get_session_history("audit")
    assert any(m.text == "I want bread" for m in hist.messages)
