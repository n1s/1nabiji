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

from fastapi import APIRouter, Query

from merchant import main as merchant_main
from payment import main as payment_main

router = APIRouter(prefix="/api", tags=["orders"])


def _lines_for(cart_id: str | None) -> tuple[list[dict[str, Any]], str]:
    """The cart's lines and the shop's name, or nothing when it is gone."""
    if not cart_id:
        return [], ""
    try:
        cart = merchant_main.ucp_service.get_cart(cart_id)
    except Exception:  # noqa: BLE001 - a missing cart is not a failed list
        return [], ""
    if cart is None:
        return [], ""
    lines = [
        {
            "item_id": ln.item_id,
            "name_ka": ln.name.ka or ln.name.en,
            "name_en": ln.name.en or ln.name.ka,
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
