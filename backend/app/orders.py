"""What the family actually bought.

The payment rows say how much and whether it went through; the cart behind each
one says what was in it. The family's history screen needs both, and neither
service can answer alone — the payment table has never known a product name.

A cart lives on disk (`merchant/carts.json`), so an order keeps its lines across
a restart. An order whose cart has aged out of the store simply comes back with
no lines rather than failing the list.
"""

from __future__ import annotations

from typing import Any

import json
import re
import sqlite3

from fastapi import APIRouter, Query

from agent.config import settings as agent_settings
from merchant import main as merchant_main
from payment import main as payment_main

router = APIRouter(prefix="/api", tags=["orders"])

#: A catalogue name sometimes arrives with its barcode in front and invisible
#: characters behind it: fine for matching, ugly in a list of groceries.
_BARCODE_PREFIX = re.compile(r"^[\d\s/]+")
_INVISIBLE = re.compile(r"[\u200b-\u200f\u2028-\u202f\ufeff]+")


def _clean_name(name: str) -> str:
    return _INVISIBLE.sub("", _BARCODE_PREFIX.sub("", name or "")).strip()


def _recorded_lines(cart_id: str) -> tuple[list[dict[str, Any]], str]:
    """What the agent recorded for this cart when it built it.

    A live cart expires within the hour, so the merchant's store cannot answer
    for yesterday. The conversation is the durable record: the agent wrote the
    basket it proposed, lines and all, and that is what the family ordered.
    """
    try:
        db = sqlite3.connect(f"file:{agent_settings.db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return [], ""
    try:
        row = db.execute(
            "select basket_json from conversation_messages"
            " where cart_id = ? and basket_json is not null"
            " order by created_at desc limit 1",
            (cart_id,),
        ).fetchone()
    except sqlite3.Error:
        return [], ""
    finally:
        db.close()
    if not row or not row[0]:
        return [], ""
    try:
        basket = json.loads(row[0])
    except json.JSONDecodeError:
        return [], ""
    lines = [
        {
            "item_id": line.get("item_id"),
            "name_ka": _clean_name(line.get("name_ka") or line.get("name_en") or ""),
            "name_en": _clean_name(line.get("name_en") or line.get("name_ka") or ""),
            "category": line.get("category"),
            "quantity": line.get("quantity") or 1,
            "unit_price_gel": line.get("unit_price_gel"),
            "line_total_gel": line.get("line_total_gel"),
        }
        for line in (basket.get("lines") or [])
    ]
    return lines, str(basket.get("venue_name") or "")


def _lines_for(cart_id: str | None) -> tuple[list[dict[str, Any]], str]:
    """The cart's lines and the shop's name, or nothing when it is gone."""
    if not cart_id:
        return [], ""
    try:
        cart = merchant_main.ucp_service.get_cart(cart_id)
    except Exception:  # noqa: BLE001 - a missing cart is not a failed list
        return [], ""
    if cart is None:
        # The cart has aged out of the merchant's store; the conversation still
        # remembers what was in it.
        return _recorded_lines(cart_id)
    lines = [
        {
            "item_id": ln.item_id,
            "name_ka": _clean_name(ln.name.ka or ln.name.en),
            "name_en": _clean_name(ln.name.en or ln.name.ka),
            "category": ln.category,
            "quantity": ln.quantity,
            "unit_price_gel": ln.unit_price_gel,
            "line_total_gel": ln.line_total_gel,
        }
        for ln in cart.items
    ]
    return lines, cart.venue_name or cart.merchant_id


@router.get("/orders")
async def orders(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    """Payments, each with the products behind it."""
    payments = payment_main.service.db.list_payments(limit=limit)
    out: list[dict[str, Any]] = []
    for row in payments:
        lines, shop = _lines_for(row.get("cart_id"))
        out.append(
            {
                "pay_id": row.get("pay_id"),
                "order_id": row.get("order_id"),
                "cart_id": row.get("cart_id"),
                "amount_gel": row.get("amount_gel"),
                "status": row.get("status"),
                "created_at": row.get("created_at"),
                "merchant": shop,
                "items": lines,
            }
        )
    return {"orders": out}
