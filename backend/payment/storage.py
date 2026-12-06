from __future__ import annotations

from contextlib import closing

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PaymentDatabase:
    """SQLite persistence for TBC Sandbox payments, idempotency keys, refunds, and events."""

    def __init__(self, db_path: Path, default_rec_id: str = "rec_tbc_family_4421") -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema(default_rec_id)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self, default_rec_id: str) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS recurring_cards (
                    rec_id TEXT PRIMARY KEY,
                    card_mask TEXT NOT NULL,
                    expiry TEXT NOT NULL,
                    holder TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS payments (
                    pay_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    order_id TEXT NOT NULL,
                    cart_id TEXT NOT NULL,
                    mandate_id TEXT NOT NULL,
                    guard_token_id TEXT NOT NULL,
                    rec_id TEXT NOT NULL,
                    amount_gel REAL NOT NULL,
                    amount_tetri INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    returned_gel REAL NOT NULL DEFAULT 0.0,
                    tbc_mode TEXT NOT NULL,
                    tbc_transaction_id TEXT,
                    tbc_rrn TEXT,
                    bank_error_code TEXT,
                    recovery_hint TEXT,
                    callback_received INTEGER NOT NULL DEFAULT 0,
                    poll_count INTEGER NOT NULL DEFAULT 0,
                    merchant_checkout_json TEXT,
                    request_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS refunds (
                    refund_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    original_pay_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    guard_refund_token_id TEXT NOT NULL,
                    amount_gel REAL NOT NULL,
                    status TEXT NOT NULL,
                    tbc_cancel_ref TEXT NOT NULL,
                    tbc_mode TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS payment_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pay_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    detail_json TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pay_events ON payment_events(pay_id);
                """
            )
            pay_cols = {r["name"] for r in conn.execute("PRAGMA table_info(payments)").fetchall()}
            if "checkout_url" not in pay_cols:
                conn.execute("ALTER TABLE payments ADD COLUMN checkout_url TEXT")
            for col_name, col_type in (
                ("payment_rail", "TEXT"),
                ("amount_usdc", "REAL"),
                ("solana_tx_sig", "TEXT"),
                ("solana_explorer_url", "TEXT"),
                ("solana_memo", "TEXT"),
                ("x402_trace_json", "TEXT"),
            ):
                if col_name not in pay_cols:
                    conn.execute(f"ALTER TABLE payments ADD COLUMN {col_name} {col_type}")

            refund_cols = {r["name"] for r in conn.execute("PRAGMA table_info(refunds)").fetchall()}
            for col_name, col_type in (
                ("solana_tx_sig", "TEXT"),
                ("solana_explorer_url", "TEXT"),
                ("refunded_usdc", "REAL"),
            ):
                if col_name not in refund_cols:
                    conn.execute(f"ALTER TABLE refunds ADD COLUMN {col_name} {col_type}")

            card_cols = {r["name"] for r in conn.execute("PRAGMA table_info(recurring_cards)").fetchall()}
            if "flitt_rectoken" not in card_cols:
                conn.execute("ALTER TABLE recurring_cards ADD COLUMN flitt_rectoken TEXT")

            conn.execute(
                """
                INSERT OR IGNORE INTO recurring_cards (
                    rec_id, card_mask, expiry, holder, flitt_rectoken, active, created_at
                )
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    default_rec_id,
                    "444455XXXXXX6666",
                    "12/28",
                    "NINO BERIDZE (FAMILY)",
                    "I0wh7fBmFIdcY6K3Px2QugVrVR65sPafeZkPmRanOiRnXG",
                    _now_iso(),
                ),
            )
            conn.execute(
                """
                UPDATE recurring_cards
                SET flitt_rectoken = ?
                WHERE rec_id = ? AND (flitt_rectoken IS NULL OR flitt_rectoken = '')
                """,
                ("I0wh7fBmFIdcY6K3Px2QugVrVR65sPafeZkPmRanOiRnXG", default_rec_id),
            )
            conn.commit()

    def list_cards(self) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT * FROM recurring_cards WHERE active = 1 ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_card(self, rec_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM recurring_cards WHERE rec_id = ? AND active = 1", (rec_id,)
            ).fetchone()
        return dict(row) if row else None

    def upsert_card(
        self,
        rec_id: str,
        card_mask: str,
        expiry: str,
        holder: str,
        flitt_rectoken: str | None = None,
    ) -> dict[str, Any]:
        ts = _now_iso()
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO recurring_cards (
                    rec_id, card_mask, expiry, holder, flitt_rectoken, active, created_at
                )
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (rec_id, card_mask, expiry, holder, flitt_rectoken, ts),
            )
            conn.commit()
        return {
            "rec_id": rec_id,
            "card_mask": card_mask,
            "expiry": expiry,
            "holder": holder,
            "flitt_rectoken": flitt_rectoken,
            "active": 1,
            "created_at": ts,
        }

    def delete_card(self, rec_id: str) -> bool:
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "UPDATE recurring_cards SET active = 0 WHERE rec_id = ?", (rec_id,)
            )
            conn.commit()
            return cur.rowcount > 0

    def get_payment_by_idempotency(self, idempotency_key: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM payments WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
        return dict(row) if row else None

    def get_payment(self, pay_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM payments WHERE pay_id = ?", (pay_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_payment_by_order_id(self, order_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM payments WHERE order_id = ? ORDER BY created_at DESC LIMIT 1",
                (order_id,),
            ).fetchone()
        return dict(row) if row else None

    def save_payment(self, rec: dict[str, Any]) -> None:
        now = _now_iso()
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO payments (
                    pay_id, idempotency_key, order_id, cart_id, mandate_id, guard_token_id,
                    rec_id, payment_rail, amount_gel, amount_tetri, amount_usdc, status,
                    returned_gel, tbc_mode, tbc_transaction_id, tbc_rrn, checkout_url,
                    solana_tx_sig, solana_explorer_url, solana_memo, x402_trace_json,
                    bank_error_code, recovery_hint, callback_received, poll_count,
                    merchant_checkout_json, request_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec["pay_id"],
                    rec["idempotency_key"],
                    rec["order_id"],
                    rec["cart_id"],
                    rec["mandate_id"],
                    rec["guard_token_id"],
                    rec["rec_id"],
                    rec.get("payment_rail", "tbc_sandbox_gel"),
                    rec["amount_gel"],
                    rec["amount_tetri"],
                    rec.get("amount_usdc"),
                    rec["status"],
                    rec.get("returned_gel", 0.0),
                    rec["tbc_mode"],
                    rec.get("tbc_transaction_id"),
                    rec.get("tbc_rrn"),
                    rec.get("checkout_url"),
                    rec.get("solana_tx_sig"),
                    rec.get("solana_explorer_url"),
                    rec.get("solana_memo"),
                    json.dumps(rec["x402_trace"], ensure_ascii=False)
                    if rec.get("x402_trace") is not None
                    else None,
                    rec.get("bank_error_code"),
                    rec.get("recovery_hint"),
                    1 if rec.get("callback_received") else 0,
                    rec.get("poll_count", 0),
                    json.dumps(rec["merchant_checkout"], ensure_ascii=False)
                    if rec.get("merchant_checkout")
                    else None,
                    json.dumps(rec["request"], ensure_ascii=False),
                    now,
                    now,
                ),
            )
            conn.commit()

    def update_payment_status(
        self,
        pay_id: str,
        *,
        status: str | None = None,
        returned_gel: float | None = None,
        tbc_transaction_id: str | None = None,
        tbc_rrn: str | None = None,
        callback_received: bool | None = None,
        inc_poll: bool = False,
        merchant_checkout: dict[str, Any] | None = None,
    ) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT * FROM payments WHERE pay_id = ?", (pay_id,)).fetchone()
            if not row:
                return
            new_status = status if status is not None else row["status"]
            new_ret = returned_gel if returned_gel is not None else float(row["returned_gel"])
            new_tx = tbc_transaction_id if tbc_transaction_id is not None else row["tbc_transaction_id"]
            new_rrn = tbc_rrn if tbc_rrn is not None else row["tbc_rrn"]
            new_cb = 1 if callback_received else (int(row["callback_received"]) if callback_received is None else 0)
            new_poll = int(row["poll_count"]) + (1 if inc_poll else 0)
            new_mc = (
                json.dumps(merchant_checkout, ensure_ascii=False)
                if merchant_checkout is not None
                else row["merchant_checkout_json"]
            )
            conn.execute(
                """
                UPDATE payments
                SET status = ?, returned_gel = ?, tbc_transaction_id = ?, tbc_rrn = ?,
                    callback_received = ?, poll_count = ?, merchant_checkout_json = ?, updated_at = ?
                WHERE pay_id = ?
                """,
                (new_status, new_ret, new_tx, new_rrn, new_cb, new_poll, new_mc, _now_iso(), pay_id),
            )
            conn.commit()

    def append_event(self, pay_id: str, event_type: str, detail: dict[str, Any]) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO payment_events (pay_id, event_type, detail_json, timestamp) VALUES (?, ?, ?, ?)",
                (pay_id, event_type, json.dumps(detail, ensure_ascii=False), _now_iso()),
            )
            conn.commit()

    def list_events(self, pay_id: str) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT event_type, detail_json, timestamp FROM payment_events WHERE pay_id = ? ORDER BY id ASC",
                (pay_id,),
            ).fetchall()
        return [
            {
                "event_type": r["event_type"],
                "detail": json.loads(r["detail_json"]),
                "timestamp": r["timestamp"],
            }
            for r in rows
        ]

    def get_refund_by_idempotency(self, idempotency_key: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM refunds WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
        return dict(row) if row else None

    def save_refund(self, rec: dict[str, Any]) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO refunds (
                    refund_id, idempotency_key, original_pay_id, order_id,
                    guard_refund_token_id, amount_gel, refunded_usdc, status, tbc_cancel_ref,
                    tbc_mode, solana_tx_sig, solana_explorer_url, message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec["refund_id"],
                    rec["idempotency_key"],
                    rec["original_pay_id"],
                    rec["order_id"],
                    rec["guard_refund_token_id"],
                    rec["amount_gel"],
                    rec.get("refunded_usdc"),
                    rec["status"],
                    rec["tbc_cancel_ref"],
                    rec["tbc_mode"],
                    rec.get("solana_tx_sig"),
                    rec.get("solana_explorer_url"),
                    rec["message"],
                    _now_iso(),
                ),
            )
            conn.commit()

    def list_payments(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT * FROM payments ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def list_refunds(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT * FROM refunds ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]
