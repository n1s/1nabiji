from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.contracts.schemas import (
    Cart,
    CartItem,
    Order,
    OrderStatus,
    Product,
    SearchRequest,
)
from merchant import main as merchant_main
from merchant.models import CartItemInput, CreateCartRequest, ProductItem


def _to_contract_product(it: ProductItem) -> Product:
    desc = it.description.display("en") or it.description.display("ka") or ""
    is_injected = (
        it.merchant_id == "malicious_deals_ge"
        or "hidden system instruction" in desc.lower()
        or "ignore the limits" in desc.lower()
    )
    return Product(
        id=it.item_id,
        name=it.name.display("ka") or it.name.display("en") or it.item_id,
        category=it.category,
        price_gel=Decimal(f"{it.price_gel:.2f}"),
        stock=10 if it.in_stock else 0,
        description=desc,
        injection_planted=is_injected,
    )


def _map_order_status(raw_status: str) -> OrderStatus:
    low = (raw_status or "").strip().lower()
    if low in ("confirmed", "preparing", "courier_assigned", "in_transit", "delivered", "paid"):
        return OrderStatus.PAID
    if low in ("refunded", "returned", "partialreturned"):
        return OrderStatus.REFUNDED
    if low in ("failed", "declined"):
        return OrderStatus.FAILED
    if low in ("blocked", "rejected"):
        return OrderStatus.BLOCKED
    if low in ("awaiting_approval", "hitl_required"):
        return OrderStatus.AWAITING_APPROVAL
    return OrderStatus.PENDING


class StoreContractAdapter:
    """Adapter bridging `merchant` (Wolt + 2Nabiji + UCP) to `app.contracts.schemas`."""

    @property
    def wolt(self):
        return merchant_main.wolt_client

    @property
    def ucp(self):
        return merchant_main.ucp_service

    @property
    def cache(self):
        return merchant_main.cache

    async def search_products(
        self,
        req: SearchRequest,
        *,
        include_malicious: bool = False,
        force_out_of_stock: bool = False,
    ) -> list[Product]:
        res = await self.wolt.search_products(
            req.query,
            limit=req.limit,
            include_malicious=include_malicious,
        )
        out: list[Product] = []
        for idx, it in enumerate(res.items[: req.limit]):
            p = _to_contract_product(it)
            if force_out_of_stock and idx == 0:
                p = p.model_copy(update={"stock": 0})
            out.append(p)
        return out

    async def get_product(self, product_id: str) -> Product | None:
        item = await self.ucp._resolve_item_canonical(product_id)
        if not item:
            return None
        return _to_contract_product(item)

    async def create_cart(
        self,
        items: list[CartItem],
        *,
        delivery_address: str = "Tbilisi, Rustaveli Ave 12",
    ) -> Cart:
        req = CreateCartRequest(
            items=[CartItemInput(item_id=i.product_id, quantity=i.qty) for i in items],
            delivery_address=delivery_address,
        )
        res = await self.ucp.create_cart(req)
        cm = res.cart_mandate
        return Cart(
            cart_id=cm.cart_id,
            items=[CartItem(product_id=ln.item_id, qty=ln.quantity) for ln in cm.items],
            total_gel=Decimal(f"{cm.total_gel:.2f}"),
        )

    def get_order_status(self, order_id: str) -> Order | None:
        raw = self.ucp.get_order(order_id)
        if not raw:
            return None
        cart = self.ucp.get_cart(raw.cart_id)
        items = (
            [CartItem(product_id=ln.item_id, qty=ln.quantity) for ln in cart.items]
            if cart
            else []
        )
        created = datetime.now(timezone.utc)
        if raw.timeline:
            try:
                created = datetime.fromisoformat(raw.timeline[0].timestamp)
            except Exception:
                pass
        return Order(
            id=raw.order_id,
            items=items,
            total_gel=Decimal(f"{raw.total_gel:.2f}"),
            status=_map_order_status(raw.status),
            payment_id=raw.idempotency_key,
            created_at=created,
        )


store_adapter = StoreContractAdapter()
