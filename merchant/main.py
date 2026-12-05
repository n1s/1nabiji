from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from merchant.cache import JsonDiskCache
from merchant.config import CANONICAL_MERCHANTS, settings
from merchant.mcp_server import MCP_TOOLS, MerchantMCPServer
from merchant.models import (
    AdvanceOrderRequest,
    CompareStoresRequest,
    CompareStoresResponse,
    CreateCartRequest,
    CreateCartResponse,
    JSONRPCRequest,
    PriceVerifyRequest,
    PriceVerifyResponse,
    SearchResponse,
    UCPCheckoutRequest,
    UCPCheckoutResponse,
    VenueMenuResponse,
    VenueSearchResponse,
)
from merchant.translator import TranslatorService
from merchant.ucp_service import (
    UCPService,
    X402PaymentRequiredError,
    X402VerificationError,
)
from merchant.wolt_client import WoltClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

STATIC_UI = Path(__file__).resolve().parent / "static" / "index.html"
settings.thumbs_dir.mkdir(parents=True, exist_ok=True)

cache = JsonDiskCache(settings.cache_file, settings.cache_ttl_sec)
translator = TranslatorService(
    settings.translations_file, online_enabled=settings.translate_online
)
wolt_client = WoltClient(cache, translator=translator)
ucp_service = UCPService(wolt_client, cache)
mcp_server = MerchantMCPServer(cache, wolt_client, ucp_service)

app = FastAPI(
    title="ZariCart Merchant MCP + UCP Server",
    description=(
        "Unauthenticated live Wolt Tbilisi product/venue search with automatic JSON "
        "caching (cache.json fallback), test malicious prompt-injection store, and "
        "complete UCP cart/mandate/checkout/delivery layer + MCP JSON-RPC 2.0 endpoint."
    ),
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount(
    "/thumbs",
    StaticFiles(directory=str(settings.thumbs_dir)),
    name="thumbs",
)


def _offline_flag(
    force_offline: bool = False, x_simulate_wolt_offline: str | None = None
) -> bool:
    if force_offline:
        return True
    if x_simulate_wolt_offline and x_simulate_wolt_offline.lower() in {
        "1",
        "true",
        "yes",
    }:
        return True
    return False


@app.get("/health")
async def health() -> dict[str, Any]:
    stats = await cache.stats()
    return {
        "ok": True,
        "service": "merchant",
        "wolt_offline_mode": settings.wolt_offline_mode,
        "cache": stats,
    }


@app.get("/ui", include_in_schema=False)
async def test_ui() -> FileResponse:
    return FileResponse(STATIC_UI)


@app.get("/")
async def root() -> dict[str, Any]:
    return {
        "service": "ZariCart Merchant MCP + UCP Server",
        "canonical_merchants": list(CANONICAL_MERCHANTS.keys()),
        "endpoints": {
            "ui": "/ui",
            "health": "/health",
            "wolt_search": "/wolt/search?q=milk",
            "wolt_venues": "/wolt/venues?q=Carrefour",
            "wolt_venue_menu": "/wolt/venues/{venue_slug}/menu",
            "ucp_compare": "POST /ucp/compare",
            "ucp_create_cart": "POST /ucp/carts",
            "ucp_checkout": "POST /ucp/checkout",
            "ucp_order": "GET /ucp/orders/{order_id}",
            "mcp_rpc": "POST /mcp",
            "mcp_tools": "GET /mcp/tools",
            "cache_stats": "GET /cache/stats",
        },
    }


# ---------------------------------------------------------------------------
# Wolt Live Search + Auto-Cache Endpoints
# ---------------------------------------------------------------------------


@app.get("/wolt/search", response_model=SearchResponse)
async def wolt_search_get(
    q: str = Query(..., min_length=1, description="Product query (ka/en/ru)"),
    lat: float | None = Query(default=None),
    lon: float | None = Query(default=None),
    lang: str | None = Query(default=None),
    mode: str = Query(default="grocery"),
    limit: int = Query(default=30, ge=1, le=100),
    include_malicious: bool | None = Query(default=None),
    force_offline: bool = Query(default=False),
    x_simulate_wolt_offline: str | None = Header(default=None),
) -> SearchResponse:
    return await wolt_client.search_products(
        query=q,
        lat=lat,
        lon=lon,
        lang=lang,
        mode=mode,
        limit=limit,
        include_malicious=include_malicious,
        force_offline=_offline_flag(force_offline, x_simulate_wolt_offline),
    )


@app.get("/wolt/venues", response_model=VenueSearchResponse)
async def wolt_venues_get(
    q: str = Query(default="Carrefour", description="Supermarket name query"),
    lat: float | None = Query(default=None),
    lon: float | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    force_offline: bool = Query(default=False),
    x_simulate_wolt_offline: str | None = Header(default=None),
) -> VenueSearchResponse:
    return await wolt_client.search_venues(
        query=q,
        lat=lat,
        lon=lon,
        limit=limit,
        force_offline=_offline_flag(force_offline, x_simulate_wolt_offline),
    )


@app.get("/wolt/venues/{venue_slug}/menu", response_model=VenueMenuResponse)
async def wolt_venue_menu_get(
    venue_slug: str,
    q: str | None = Query(default=None, description="Optional in-venue search query"),
    limit: int = Query(default=30, ge=1, le=100),
    force_offline: bool = Query(default=False),
    x_simulate_wolt_offline: str | None = Header(default=None),
) -> VenueMenuResponse:
    return await wolt_client.get_venue_menu(
        venue_slug=venue_slug,
        query=q,
        limit=limit,
        force_offline=_offline_flag(force_offline, x_simulate_wolt_offline),
    )


# ---------------------------------------------------------------------------
# UCP (Universal Commerce Protocol) Layer
# ---------------------------------------------------------------------------


@app.post("/ucp/compare", response_model=CompareStoresResponse)
async def ucp_compare(
    req: CompareStoresRequest,
    force_offline: bool = Query(default=False),
    x_simulate_wolt_offline: str | None = Header(default=None),
) -> CompareStoresResponse:
    return await ucp_service.compare_stores(
        req, force_offline=_offline_flag(force_offline, x_simulate_wolt_offline)
    )


@app.post("/ucp/carts", response_model=CreateCartResponse)
async def ucp_create_cart(req: CreateCartRequest) -> CreateCartResponse:
    try:
        return await ucp_service.create_cart(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/ucp/carts/{cart_id}")
async def ucp_get_cart(cart_id: str) -> dict[str, Any]:
    cart = ucp_service.get_cart(cart_id)
    if not cart:
        raise HTTPException(status_code=404, detail=f"Cart '{cart_id}' not found")
    return {"cart_id": cart_id, "cart_mandate": cart.model_dump()}


@app.post("/ucp/prices/verify", response_model=PriceVerifyResponse)
async def ucp_verify_prices(req: PriceVerifyRequest) -> PriceVerifyResponse:
    return await ucp_service.verify_prices(req)


@app.post("/ucp/checkout", response_model=UCPCheckoutResponse)
async def ucp_checkout(
    req: UCPCheckoutRequest,
    response: Response,
    payment_signature: str | None = Header(default=None, alias="PAYMENT-SIGNATURE"),
) -> UCPCheckoutResponse | JSONResponse:
    try:
        order, payment_resp_b64 = await ucp_service.checkout_with_x402(
            req, payment_signature_header=payment_signature
        )
        if payment_resp_b64:
            response.headers["PAYMENT-RESPONSE"] = payment_resp_b64
        return order
    except X402PaymentRequiredError as exc:
        return JSONResponse(
            status_code=402,
            headers={"PAYMENT-REQUIRED": exc.header_b64},
            content={
                "detail": "Payment Required (x402 V2 Solana USDC)",
                "order_id": exc.order_id,
                "payment_required": exc.payment_required,
            },
        )
    except X402VerificationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/ucp/orders/{order_id}", response_model=UCPCheckoutResponse)
async def ucp_get_order(order_id: str) -> UCPCheckoutResponse:
    order = ucp_service.get_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found")
    return order


@app.post("/ucp/orders/{order_id}/advance", response_model=UCPCheckoutResponse)
async def ucp_advance_order(
    order_id: str, req: AdvanceOrderRequest = AdvanceOrderRequest()
) -> UCPCheckoutResponse:
    try:
        return ucp_service.advance_order(order_id, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Cache Management & Warmup Endpoints
# ---------------------------------------------------------------------------


@app.get("/cache/stats")
async def cache_stats() -> dict[str, Any]:
    return await cache.stats()


@app.post("/cache/warm")
async def cache_warm(
    queries: list[str] | None = None,
) -> dict[str, Any]:
    target_queries = queries or [
        "milk",
        "bread",
        "eggs",
        "cheese",
        "water",
        "რძე",
        "პური",
        "კვერცხი",
        "ყველი",
    ]
    results = []
    for q in target_queries:
        res = await wolt_client.search_products(
            q, limit=25, include_malicious=False
        )
        results.append(
            {"query": q, "data_source": res.data_source, "count": res.count}
        )
    return {"warmed": results, "cache": await cache.stats()}


# ---------------------------------------------------------------------------
# MCP (Model Context Protocol) JSON-RPC 2.0 Endpoints
# ---------------------------------------------------------------------------


@app.get("/mcp/tools")
async def mcp_list_tools() -> dict[str, Any]:
    return {"tools": MCP_TOOLS}


@app.post("/mcp")
async def mcp_rpc_endpoint(req: JSONRPCRequest) -> Response:
    resp = await mcp_server.handle_rpc(req.model_dump())
    if resp is None:
        return Response(status_code=204)
    import json

    return Response(
        content=json.dumps(resp, ensure_ascii=False),
        media_type="application/json",
    )


if __name__ == "__main__":
    uvicorn.run(
        "merchant.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )
