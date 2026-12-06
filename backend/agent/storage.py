from __future__ import annotations

from contextlib import closing

import json
import sqlite3
import threading
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.intent import RequestedItemSpec
from agent.models import (
    BasketSummary,
    ChatMessageRecord,
    QuarantinedProduct,
    SessionHistoryResponse,
    SessionSummaryRecord,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentHistoryDatabase:
    """SQLite (WAL) persistence for grandparent conversation history & resumable chat/phone sessions."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    channel TEXT NOT NULL DEFAULT 'web_chat',
                    caller_phone TEXT,
                    user_id TEXT NOT NULL DEFAULT 'parent_tbilisi_nino',
                    mandate_id TEXT,
                    language TEXT NOT NULL DEFAULT 'auto',
                    delivery_address TEXT NOT NULL DEFAULT 'Tbilisi, Rustaveli Ave 12',
                    preferred_merchant TEXT,
                    active_specs_json TEXT NOT NULL DEFAULT '[]',
                    pending_basket_json TEXT,
                    last_transcript TEXT NOT NULL DEFAULT '',
                    last_order_id TEXT,
                    last_price_comparison_ka TEXT NOT NULL DEFAULT '',
                    last_price_comparison_en TEXT NOT NULL DEFAULT '',
                    history_json TEXT NOT NULL DEFAULT '[]',
                    safe_products_json TEXT NOT NULL DEFAULT '{}',
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    ended_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_sessions_updated
                    ON sessions(updated_at DESC);

                CREATE INDEX IF NOT EXISTS idx_sessions_phone
                    ON sessions(caller_phone, updated_at DESC);

                CREATE TABLE IF NOT EXISTS conversation_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT NOT NULL UNIQUE,
                    session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
                    turn_index INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT 'web_chat',
                    language TEXT NOT NULL DEFAULT 'auto',
                    text TEXT NOT NULL,
                    raw_stt_text TEXT,
                    audio_path TEXT,
                    latency_ms INTEGER,
                    intent_action TEXT,
                    model TEXT,
                    used_llm INTEGER NOT NULL DEFAULT 0,
                    cart_id TEXT,
                    order_id TEXT,
                    pay_id TEXT,
                    policy_decision TEXT,
                    basket_json TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_messages_session_id
                    ON conversation_messages(session_id, id ASC);

                CREATE INDEX IF NOT EXISTS idx_messages_created
                    ON conversation_messages(created_at DESC);
                """
            )

    def ensure_session(
        self,
        session_id: str,
        *,
        channel: str = "web_chat",
        caller_phone: str | None = None,
        user_id: str = "parent_tbilisi_nino",
        mandate_id: str | None = None,
        language: str = "auto",
        delivery_address: str = "Tbilisi, Rustaveli Ave 12",
    ) -> None:
        now = _now_iso()
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT session_id FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if not row:
                conn.execute(
                    """
                    INSERT INTO sessions (
                        session_id, channel, caller_phone, user_id, mandate_id,
                        language, delivery_address, started_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        channel,
                        caller_phone,
                        user_id,
                        mandate_id,
                        language,
                        delivery_address,
                        now,
                        now,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE sessions
                    SET channel = COALESCE(NULLIF(?, ''), channel),
                        caller_phone = COALESCE(?, caller_phone),
                        user_id = COALESCE(NULLIF(?, ''), user_id),
                        mandate_id = COALESCE(?, mandate_id),
                        language = CASE WHEN ? != 'auto' THEN ? ELSE language END,
                        delivery_address = COALESCE(NULLIF(?, ''), delivery_address),
                        updated_at = ?
                    WHERE session_id = ?
                    """,
                    (
                        channel,
                        caller_phone,
                        user_id,
                        mandate_id,
                        language,
                        language,
                        delivery_address,
                        now,
                        session_id,
                    ),
                )

    def save_session_state(
        self,
        *,
        session_id: str,
        channel: str,
        caller_phone: str | None,
        user_id: str,
        mandate_id: str | None,
        language: str,
        delivery_address: str,
        preferred_merchant: str | None,
        active_specs: list[RequestedItemSpec],
        pending_basket: BasketSummary | None,
        last_transcript: str,
        last_order_id: str | None,
        last_price_comparison_ka: str,
        last_price_comparison_en: str,
        history: list[dict[str, Any]],
        last_safe_products: dict[str, QuarantinedProduct],
        ended_at: str | None = None,
    ) -> None:
        self.ensure_session(
            session_id,
            channel=channel,
            caller_phone=caller_phone,
            user_id=user_id,
            mandate_id=mandate_id,
            language=language,
            delivery_address=delivery_address,
        )
        now = _now_iso()
        specs_json = json.dumps([asdict(sp) for sp in active_specs], ensure_ascii=False)
        basket_json = (
            json.dumps(pending_basket.model_dump(), ensure_ascii=False)
            if pending_basket is not None
            else None
        )
        history_json = json.dumps(history[-20:], ensure_ascii=False)
        # Store compact safe product entries (keep latest 60 items so unit_size/labels survive restarts)
        safe_items = list(last_safe_products.items())[-60:]
        safe_json = json.dumps(
            {k: v.model_dump() for k, v in safe_items}, ensure_ascii=False
        )
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                UPDATE sessions
                SET channel = ?,
                    caller_phone = COALESCE(?, caller_phone),
                    user_id = ?,
                    mandate_id = ?,
                    language = CASE WHEN ? != 'auto' THEN ? ELSE language END,
                    delivery_address = ?,
                    preferred_merchant = ?,
                    active_specs_json = ?,
                    pending_basket_json = ?,
                    last_transcript = ?,
                    last_order_id = ?,
                    last_price_comparison_ka = ?,
                    last_price_comparison_en = ?,
                    history_json = ?,
                    safe_products_json = ?,
                    updated_at = ?,
                    ended_at = COALESCE(?, ended_at)
                WHERE session_id = ?
                """,
                (
                    channel,
                    caller_phone,
                    user_id,
                    mandate_id,
                    language,
                    language,
                    delivery_address,
                    preferred_merchant,
                    specs_json,
                    basket_json,
                    last_transcript,
                    last_order_id,
                    last_price_comparison_ka,
                    last_price_comparison_en,
                    history_json,
                    safe_json,
                    now,
                    ended_at,
                    session_id,
                ),
            )

    def load_session_row(self, session_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return dict(row) if row else None

    def find_latest_session_by_phone(self, caller_phone: str) -> str | None:
        phone = (caller_phone or "").strip()
        if not phone:
            return None
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                """
                SELECT session_id FROM sessions
                WHERE caller_phone = ? AND ended_at IS NULL
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (phone,),
            ).fetchone()
            return str(row["session_id"]) if row else None

    def append_message(
        self,
        *,
        session_id: str,
        role: str,
        text: str,
        channel: str = "web_chat",
        language: str = "auto",
        raw_stt_text: str | None = None,
        audio_path: str | None = None,
        latency_ms: int | None = None,
        intent_action: str | None = None,
        model: str | None = None,
        used_llm: bool = False,
        cart_id: str | None = None,
        order_id: str | None = None,
        pay_id: str | None = None,
        policy_decision: str | None = None,
        basket: BasketSummary | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ChatMessageRecord:
        now = _now_iso()
        msg_id = f"msg_{uuid.uuid4().hex[:12]}"
        basket_json = (
            json.dumps(basket.model_dump(), ensure_ascii=False)
            if basket is not None
            else None
        )
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)

        with self._lock, closing(self._connect()) as conn, conn:
            self.ensure_session(session_id, channel=channel, language=language)
            row_idx = conn.execute(
                "SELECT COALESCE(MAX(turn_index), 0) AS max_turn FROM conversation_messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            max_turn = int(row_idx["max_turn"]) if row_idx else 0
            turn_index = max_turn + 1 if role == "user" else max(1, max_turn)

            cur = conn.execute(
                """
                INSERT INTO conversation_messages (
                    message_id, session_id, turn_index, role, channel, language,
                    text, raw_stt_text, audio_path, latency_ms, intent_action,
                    model, used_llm, cart_id, order_id, pay_id, policy_decision,
                    basket_json, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_id,
                    session_id,
                    turn_index,
                    role,
                    channel,
                    language,
                    text,
                    raw_stt_text,
                    audio_path,
                    latency_ms,
                    intent_action,
                    model,
                    1 if used_llm else 0,
                    cart_id,
                    order_id,
                    pay_id,
                    policy_decision,
                    basket_json,
                    meta_json,
                    now,
                ),
            )
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE session_id = ?",
                (now, session_id),
            )
            inserted_id = int(cur.lastrowid or 0)

        return ChatMessageRecord(
            id=inserted_id,
            message_id=msg_id,
            session_id=session_id,
            turn_index=turn_index,
            role=role,  # type: ignore[arg-type]
            channel=channel,
            language=language,
            text=text,
            raw_stt_text=raw_stt_text,
            audio_path=audio_path,
            latency_ms=latency_ms,
            intent_action=intent_action,
            model=model,
            used_llm=used_llm,
            cart_id=cart_id,
            order_id=order_id,
            pay_id=pay_id,
            policy_decision=policy_decision,
            basket=basket,
            metadata=metadata or {},
            created_at=now,
        )

    def get_session_history(
        self, session_id: str, *, limit: int = 200
    ) -> SessionHistoryResponse:
        with self._lock, closing(self._connect()) as conn, conn:
            s_row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if not s_row:
                return SessionHistoryResponse(session=None, messages=[], exists=False)

            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM conversation_messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            total_count = int(cnt_row["cnt"]) if cnt_row else 0
            last_row = conn.execute(
                "SELECT text FROM conversation_messages WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                (session_id,),
            ).fetchone()
            last_preview = str(last_row["text"]) if last_row else ""

            m_rows = conn.execute(
                """
                SELECT * FROM conversation_messages
                WHERE session_id = ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (session_id, max(1, min(1000, limit))),
            ).fetchall()

        messages: list[ChatMessageRecord] = []
        for r in m_rows:
            basket = (
                BasketSummary.model_validate_json(r["basket_json"])
                if r["basket_json"]
                else None
            )
            messages.append(
                ChatMessageRecord(
                    id=int(r["id"]),
                    message_id=str(r["message_id"]),
                    session_id=str(r["session_id"]),
                    turn_index=int(r["turn_index"]),
                    role=str(r["role"]),  # type: ignore[arg-type]
                    channel=str(r["channel"]),
                    language=str(r["language"]),
                    text=str(r["text"]),
                    raw_stt_text=r["raw_stt_text"],
                    audio_path=r["audio_path"],
                    latency_ms=r["latency_ms"],
                    intent_action=r["intent_action"],
                    model=r["model"],
                    used_llm=bool(r["used_llm"]),
                    cart_id=r["cart_id"],
                    order_id=r["order_id"],
                    pay_id=r["pay_id"],
                    policy_decision=r["policy_decision"],
                    basket=basket,
                    metadata=json.loads(r["metadata_json"] or "{}"),
                    created_at=str(r["created_at"]),
                )
            )

        session_summary = SessionSummaryRecord(
            session_id=str(s_row["session_id"]),
            channel=str(s_row["channel"]),
            caller_phone=s_row["caller_phone"],
            user_id=str(s_row["user_id"]),
            mandate_id=s_row["mandate_id"],
            language=str(s_row["language"]),
            delivery_address=str(s_row["delivery_address"]),
            preferred_merchant=s_row["preferred_merchant"],
            last_order_id=s_row["last_order_id"],
            has_pending_basket=bool(s_row["pending_basket_json"]),
            message_count=total_count,
            last_message_preview=last_preview[:160],
            started_at=str(s_row["started_at"]),
            updated_at=str(s_row["updated_at"]),
            ended_at=s_row["ended_at"],
        )
        return SessionHistoryResponse(
            session=session_summary,
            messages=messages,
            exists=True,
        )

    def list_sessions(
        self,
        *,
        limit: int = 30,
        offset: int = 0,
        channel: str | None = None,
        caller_phone: str | None = None,
        user_id: str | None = None,
    ) -> list[SessionSummaryRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if channel:
            clauses.append("s.channel = ?")
            params.append(channel)
        if caller_phone:
            clauses.append("s.caller_phone = ?")
            params.append(caller_phone)
        if user_id:
            clauses.append("s.user_id = ?")
            params.append(user_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([max(1, min(200, limit)), max(0, offset)])

        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                f"""
                SELECT s.*,
                       (SELECT COUNT(*) FROM conversation_messages m WHERE m.session_id = s.session_id) AS msg_count,
                       (SELECT m.text FROM conversation_messages m WHERE m.session_id = s.session_id ORDER BY m.id DESC LIMIT 1) AS last_text
                FROM sessions s
                {where_sql}
                ORDER BY s.updated_at DESC
                LIMIT ? OFFSET ?
                """,
                params,
            ).fetchall()

        return [
            SessionSummaryRecord(
                session_id=str(r["session_id"]),
                channel=str(r["channel"]),
                caller_phone=r["caller_phone"],
                user_id=str(r["user_id"]),
                mandate_id=r["mandate_id"],
                language=str(r["language"]),
                delivery_address=str(r["delivery_address"]),
                preferred_merchant=r["preferred_merchant"],
                last_order_id=r["last_order_id"],
                has_pending_basket=bool(r["pending_basket_json"]),
                message_count=int(r["msg_count"] or 0),
                last_message_preview=str(r["last_text"] or "")[:160],
                started_at=str(r["started_at"]),
                updated_at=str(r["updated_at"]),
                ended_at=r["ended_at"],
            )
            for r in rows
        ]

    def end_session(self, session_id: str) -> None:
        now = _now_iso()
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE sessions SET ended_at = ?, updated_at = ? WHERE session_id = ?",
                (now, now, session_id),
            )

    def expire_stale_session(
        self, session_id: str, timeout_min: float
    ) -> bool:
        """Abandon a purchase session that stalled past `timeout_min`.

        A session that started and was never completed keeps a pending basket
        alive indefinitely, so a shopper could confirm a cart built hours ago, at
        prices that have since moved. Expiry clears the pending basket and the
        requested specs and marks the session ended, so the next turn starts
        clean instead of resurrecting a stale cart.

        Returns True when this call expired the session. Never touches a session
        that is already ended or that is still inside its window.
        """
        if timeout_min <= 0:
            return False
        row = self.load_session_row(session_id)
        if not row or row.get("ended_at"):
            return False
        last = row.get("updated_at") or row.get("started_at")
        if not last:
            return False
        try:
            last_dt = datetime.fromisoformat(str(last))
        except ValueError:
            return False
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        idle_min = (datetime.now(timezone.utc) - last_dt).total_seconds() / 60.0
        if idle_min < timeout_min:
            return False

        now = _now_iso()
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                UPDATE sessions
                   SET ended_at = ?, updated_at = ?,
                       pending_basket_json = NULL,
                       active_specs_json = '[]'
                 WHERE session_id = ? AND ended_at IS NULL
                """,
                (now, now, session_id),
            )
        return True
