from __future__ import annotations

from contextlib import closing

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GENESIS_HASH = "0" * 64


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def compute_audit_entry_hash(
    seq: int,
    timestamp: str,
    actor: str,
    action: str,
    decision: str,
    details_json: str,
    prev_hash: str,
) -> str:
    raw = f"{seq}|{timestamp}|{actor}|{action}|{decision}|{details_json}|{prev_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class GuardDatabase:
    """SQLite persistence + append-only SHA-256 hash-chain Audit Log for Guard."""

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
                CREATE TABLE IF NOT EXISTS mandates (
                    mandate_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS fx_quotes (
                    quote_id TEXT PRIMARY KEY,
                    gel_per_usd REAL NOT NULL,
                    usdc_per_gel REAL NOT NULL,
                    source TEXT NOT NULL,
                    stale INTEGER NOT NULL DEFAULT 0,
                    fetched_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS daily_usage (
                    mandate_id TEXT NOT NULL,
                    day_utc TEXT NOT NULL,
                    orders_count INTEGER NOT NULL DEFAULT 0,
                    spent_gel REAL NOT NULL DEFAULT 0.0,
                    PRIMARY KEY (mandate_id, day_utc)
                );

                CREATE TABLE IF NOT EXISTS issued_tokens (
                    token_id TEXT PRIMARY KEY,
                    token_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    consumed INTEGER NOT NULL DEFAULT 0,
                    consumed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS hitl_requests (
                    hitl_id TEXT PRIMARY KEY,
                    mandate_id TEXT NOT NULL,
                    cart_id TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    canonical_total_gel REAL NOT NULL,
                    fx_quote_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    decided_by TEXT,
                    decision_note TEXT,
                    payment_token_json TEXT,
                    created_at TEXT NOT NULL,
                    decided_at TEXT
                );

                CREATE TABLE IF NOT EXISTS refund_claims (
                    order_id TEXT PRIMARY KEY,
                    mandate_id TEXT NOT NULL,
                    photo_sha256 TEXT NOT NULL,
                    amount_gel REAL NOT NULL,
                    refund_token_id TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_refund_photo ON refund_claims(photo_sha256);

                CREATE TABLE IF NOT EXISTS approvers (
                    approver_id TEXT PRIMARY KEY,
                    public_key_b64 TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    seq INTEGER PRIMARY KEY,
                    event_id TEXT NOT NULL UNIQUE,
                    timestamp TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    entry_hash TEXT NOT NULL
                );

                -- Enforce append-only semantics at SQLite level
                CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
                BEFORE UPDATE ON audit_log
                BEGIN
                    SELECT RAISE(ABORT, 'audit_log is append-only');
                END;

                CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
                BEFORE DELETE ON audit_log
                BEGIN
                    SELECT RAISE(ABORT, 'audit_log is append-only');
                END;
                """
            )
            conn.commit()

    # ------------------------------------------------------------------
    # Append-only Audit Log Hash Chain
    # ------------------------------------------------------------------
    def append_audit(
        self,
        actor: str,
        action: str,
        decision: str,
        details: dict[str, Any],
    ) -> dict[str, Any]:
        details_json = json.dumps(details, sort_keys=True, ensure_ascii=False)
        ts = _now_iso()
        event_id = f"aud_{uuid.uuid4().hex[:12]}"

        with self._lock, closing(self._connect()) as conn, conn:
            last = conn.execute(
                "SELECT seq, entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            next_seq = (int(last["seq"]) + 1) if last else 1
            prev_hash = str(last["entry_hash"]) if last else GENESIS_HASH
            entry_hash = compute_audit_entry_hash(
                next_seq, ts, actor, action, decision, details_json, prev_hash
            )
            conn.execute(
                """
                INSERT INTO audit_log
                (seq, event_id, timestamp, actor, action, decision, details_json, prev_hash, entry_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    next_seq,
                    event_id,
                    ts,
                    actor,
                    action,
                    decision,
                    details_json,
                    prev_hash,
                    entry_hash,
                ),
            )
            conn.commit()

        return {
            "seq": next_seq,
            "event_id": event_id,
            "timestamp": ts,
            "actor": actor,
            "action": action,
            "decision": decision,
            "details": details,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
        }

    def verify_audit_chain(self) -> dict[str, Any]:
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY seq ASC"
            ).fetchall()

        expected_prev = GENESIS_HASH
        broken_seq: int | None = None
        for idx, row in enumerate(rows, start=1):
            seq = int(row["seq"])
            if seq != idx or row["prev_hash"] != expected_prev:
                broken_seq = seq
                break
            recomputed = compute_audit_entry_hash(
                seq,
                row["timestamp"],
                row["actor"],
                row["action"],
                row["decision"],
                row["details_json"],
                row["prev_hash"],
            )
            if recomputed != row["entry_hash"]:
                broken_seq = seq
                break
            expected_prev = row["entry_hash"]

        latest_hash = expected_prev if rows else GENESIS_HASH
        return {
            "intact": broken_seq is None,
            "entries_count": len(rows),
            "broken_at_seq": broken_seq,
            "latest_hash": latest_hash,
        }

    def list_audit_entries(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY seq DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "seq": int(r["seq"]),
                    "event_id": r["event_id"],
                    "timestamp": r["timestamp"],
                    "actor": r["actor"],
                    "action": r["action"],
                    "decision": r["decision"],
                    "details": json.loads(r["details_json"]),
                    "prev_hash": r["prev_hash"],
                    "entry_hash": r["entry_hash"],
                }
            )
        return out

    # ------------------------------------------------------------------
    # Mandates, Daily Usage, FX, Tokens, HITL, Refunds
    # ------------------------------------------------------------------
    def save_mandate(self, mandate_id: str, payload: dict[str, Any]) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO mandates (mandate_id, payload_json, created_at) VALUES (?, ?, ?)",
                (mandate_id, json.dumps(payload, ensure_ascii=False), _now_iso()),
            )
            conn.commit()

    def list_mandates(self, limit: int = 50) -> list[dict[str, Any]]:
        """Newest first — lets a client recover the active mandate without
        keeping the id in browser storage."""
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT payload_json FROM mandates ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def get_mandate(self, mandate_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT payload_json FROM mandates WHERE mandate_id = ?",
                (mandate_id,),
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def save_fx_quote(self, quote: dict[str, Any]) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO fx_quotes
                (quote_id, gel_per_usd, usdc_per_gel, source, stale, fetched_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    quote["quote_id"],
                    quote["gel_per_usd"],
                    quote["usdc_per_gel"],
                    quote["source"],
                    1 if quote.get("stale") else 0,
                    quote["fetched_at"],
                    quote["expires_at"],
                ),
            )
            conn.commit()

    def get_fx_quote(self, quote_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM fx_quotes WHERE quote_id = ?", (quote_id,)
            ).fetchone()
        if not row:
            return None
        return {
            "quote_id": row["quote_id"],
            "base_currency": "USD",
            "quote_currency": "GEL",
            "gel_per_usd": float(row["gel_per_usd"]),
            "usdc_per_gel": float(row["usdc_per_gel"]),
            "source": row["source"],
            "stale": bool(row["stale"]),
            "fetched_at": row["fetched_at"],
            "expires_at": row["expires_at"],
        }

    def get_daily_usage(self, mandate_id: str, day_utc: str | None = None) -> tuple[int, float]:
        day = day_utc or _today_utc()
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT orders_count, spent_gel FROM daily_usage WHERE mandate_id = ? AND day_utc = ?",
                (mandate_id, day),
            ).fetchone()
        if not row:
            return 0, 0.0
        return int(row["orders_count"]), float(row["spent_gel"])

    def record_daily_usage(
        self, mandate_id: str, amount_gel: float, day_utc: str | None = None
    ) -> tuple[int, float]:
        day = day_utc or _today_utc()
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT orders_count, spent_gel FROM daily_usage WHERE mandate_id = ? AND day_utc = ?",
                (mandate_id, day),
            ).fetchone()
            new_cnt = (int(row["orders_count"]) if row else 0) + 1
            new_spent = round((float(row["spent_gel"]) if row else 0.0) + amount_gel, 2)
            conn.execute(
                """
                INSERT OR REPLACE INTO daily_usage (mandate_id, day_utc, orders_count, spent_gel)
                VALUES (?, ?, ?, ?)
                """,
                (mandate_id, day, new_cnt, new_spent),
            )
            conn.commit()
        return new_cnt, new_spent

    def save_token(self, token_id: str, token_type: str, payload: dict[str, Any]) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO issued_tokens (token_id, token_type, payload_json, consumed)
                VALUES (?, ?, ?, 0)
                """,
                (token_id, token_type, json.dumps(payload, ensure_ascii=False)),
            )
            conn.commit()

    def check_and_consume_token(
        self, token_id: str, token_type: str, consume: bool = True
    ) -> tuple[bool, str]:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT token_type, consumed FROM issued_tokens WHERE token_id = ?",
                (token_id,),
            ).fetchone()
            if not row:
                return False, "unknown_token"
            if row["token_type"] != token_type:
                return False, "token_type_mismatch"
            if int(row["consumed"]) == 1:
                return False, "token_already_consumed"
            if consume:
                conn.execute(
                    "UPDATE issued_tokens SET consumed = 1, consumed_at = ? WHERE token_id = ?",
                    (_now_iso(), token_id),
                )
                conn.commit()
        return True, "ok"

    def save_approver(self, approver_id: str, public_key_b64: str, label: str, created_at: str) -> None:
        """Remember a phone that may approve, by the key only it holds."""
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO approvers (approver_id, public_key_b64, label, created_at)"
                " VALUES (?, ?, ?, ?)",
                (approver_id, public_key_b64, label, created_at),
            )

    def get_approver(self, approver_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM approvers WHERE approver_id = ?", (approver_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_approvers(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT * FROM approvers ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_approver(self, approver_id: str) -> bool:
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM approvers WHERE approver_id = ?", (approver_id,))
        return cur.rowcount > 0

    def save_hitl_request(
        self,
        hitl_id: str,
        mandate_id: str,
        cart_id: str,
        request_json: str,
        canonical_total_gel: float,
        fx_quote_id: str,
    ) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO hitl_requests
                (hitl_id, mandate_id, cart_id, request_json, canonical_total_gel, fx_quote_id, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'PENDING', ?)
                """,
                (
                    hitl_id,
                    mandate_id,
                    cart_id,
                    request_json,
                    canonical_total_gel,
                    fx_quote_id,
                    _now_iso(),
                ),
            )
            conn.commit()

    def get_hitl_request(self, hitl_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM hitl_requests WHERE hitl_id = ?", (hitl_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_hitl_requests(
        self, status: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn, conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM hitl_requests WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM hitl_requests ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            try:
                item["request"] = json.loads(item.get("request_json") or "{}")
            except Exception:
                item["request"] = {}
            out.append(item)
        return out

    def update_hitl_decision(
        self,
        hitl_id: str,
        status: str,
        decided_by: str,
        note: str,
        payment_token: dict[str, Any] | None = None,
    ) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                UPDATE hitl_requests
                SET status = ?, decided_by = ?, decision_note = ?, payment_token_json = ?, decided_at = ?
                WHERE hitl_id = ?
                """,
                (
                    status,
                    decided_by,
                    note,
                    json.dumps(payment_token, ensure_ascii=False) if payment_token else None,
                    _now_iso(),
                    hitl_id,
                ),
            )
            conn.commit()

    def find_refund_by_order(self, order_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM refund_claims WHERE order_id = ?", (order_id,)
            ).fetchone()
        return dict(row) if row else None

    def find_refund_by_photo(self, photo_sha256: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM refund_claims WHERE photo_sha256 = ?", (photo_sha256,)
            ).fetchone()
        return dict(row) if row else None

    def save_refund_claim(
        self,
        order_id: str,
        mandate_id: str,
        photo_sha256: str,
        amount_gel: float,
        refund_token_id: str,
    ) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO refund_claims
                (order_id, mandate_id, photo_sha256, amount_gel, refund_token_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    mandate_id,
                    photo_sha256,
                    amount_gel,
                    refund_token_id,
                    _now_iso(),
                ),
            )
            conn.commit()
