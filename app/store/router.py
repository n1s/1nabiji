from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.contracts.schemas import Cart, CartItem, Order, Product, SearchRequest
from app.store.adapter import store_adapter

router = APIRouter(prefix="/api/store", tags=["store-contract"])


class StoreCreateCartBody(BaseModel):
    items: list[CartItem] = Field(..., min_length=1)
    delivery_address: str = "Tbilisi, Rustaveli Ave 12"


@router.post("/search", response_model=list[Product])
async def contract_search_products(
    req: SearchRequest,
    include_malicious: bool = Query(False),
    force_out_of_stock: bool = Query(False),
) -> list[Product]:
    return await store_adapter.search_products(
        req,
        include_malicious=include_malicious,
        force_out_of_stock=force_out_of_stock,
    )


@router.get("/products/{product_id}", response_model=Product)
async def contract_get_product(product_id: str) -> Product:
    p = await store_adapter.get_product(product_id)
    if not p:
        raise HTTPException(status_code=404, detail=f"Product '{product_id}' not found")
    return p


@router.post("/carts", response_model=Cart)
async def contract_create_cart(body: StoreCreateCartBody) -> Cart:
    try:
        return await store_adapter.create_cart(
            body.items, delivery_address=body.delivery_address
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/orders/{order_id}", response_model=Order)
async def contract_get_order(order_id: str) -> Order:
    ord_obj = store_adapter.get_order_status(order_id)
    if not ord_obj:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found")
    return ord_obj
