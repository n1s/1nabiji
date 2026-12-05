from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from merchant.cache import JsonDiskCache
from merchant.config import settings
from merchant.models import (
    AdvanceOrderRequest,
    CompareStoresRequest,
    CreateCartRequest,
    UCPCheckoutRequest,
)
from merchant.ucp_service import UCPService
from merchant.wolt_client import WoltClient

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "wolt_search_products",
        "description": (
            "Search live Tbilisi Wolt grocery products without authentication. "
            "Every response is cached to cache.json; on 429/timeout/Wi-Fi failure, "
            "automatically serves cached real Tbilisi items without crashing. "
            "May include a test malicious store with prompt injection for Quarantine LLM testing."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Product query in ka/en/ru"},
                "lat": {"type": "number"},
                "lon": {"type": "number"},
                "limit": {"type": "integer", "default": 20},
                "include_malicious": {"type": "boolean", "default": True},
                "force_offline": {"type": "boolean", "default": False},
            },
            "required": ["query"],
        },
    },
    {
        "name": "wolt_search_venues",
        "description": "Search Tbilisi supermarkets/venues on Wolt (Carrefour, Goodwill, Agrohub, etc.) with cache.json fallback.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "lat": {"type": "number"},
                "lon": {"type": "number"},
                "limit": {"type": "integer", "default": 15},
                "force_offline": {"type": "boolean", "default": False},
            },
            "required": ["query"],
        },
    },
    {
        "name": "wolt_get_venue_menu",
        "description": "Fetch items from a specific Wolt venue catalog by venue_slug (optionally filtered by query), with cache.json fallback.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "venue_slug": {"type": "string"},
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 25},
                "force_offline": {"type": "boolean", "default": False},
            },
            "required": ["venue_slug"],
        },
    },
    {
        "name": "ucp_compare_stores",
        "description": "Compare basket prices across 2-3 Tbilisi supermarkets (Carrefour Georgia, Goodwill, Agrohub) using live/cached Wolt prices.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of requested grocery items",
                },
                "price_prefs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional per-item price preference ('cheapest' | 'most_expensive' | 'default')",
                },
                "merchants": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional canonical merchant IDs e.g. ['carrefour_ge', 'goodwill_ge', 'agrohub_ge']",
                },
                "include_malicious": {"type": "boolean", "default": False},
            },
            "required": ["queries"],
        },
    },
    {
        "name": "ucp_create_cart",
        "description": "Build a single-store UCP cart from canonical item_ids and issue a signed Cart Mandate (with SHA-256 cart_hash).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "venue_slug": {"type": "string"},
                "merchant_id": {"type": "string"},
                "delivery_address": {"type": "string"},
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "item_id": {"type": "string"},
                            "quantity": {"type": "integer", "default": 1},
                        },
                        "required": ["item_id"],
                    },
                },
            },
            "required": ["items"],
        },
    },
    {
        "name": "ucp_checkout",
        "description": "Emulate UCP checkout (POST /ucp/checkout equivalent) for a Cart Mandate with idempotency.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cart_id": {"type": "string"},
                "cart_hash": {"type": "string"},
                "payment_rail": {"type": "string", "default": "tbc_sandbox_gel"},
                "payment_token": {"type": "string"},
                "idempotency_key": {"type": "string"},
            },
            "required": ["cart_id"],
        },
    },
    {
        "name": "ucp_get_order_status",
        "description": "Get or advance delivery status for a UCP order (confirmed -> preparing -> courier_assigned -> in_transit -> delivered).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string"},
                "advance": {"type": "boolean", "default": False},
                "simulate_defect": {"type": "boolean", "default": False},
            },
            "required": ["order_id"],
        },
    },
    {
        "name": "merchant_cache_status",
        "description": "Return statistics for local cache.json fallback store.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class MerchantMCPServer:
    """Self-contained Python MCP JSON-RPC 2.0 handler for HTTP and stdio transports."""

    def __init__(
        self, cache: JsonDiskCache, wolt: WoltClient, ucp: UCPService
    ) -> None:
        self.cache = cache
        self.wolt = wolt
        self.ucp = ucp

    async def handle_rpc(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        rpc_id = payload.get("id")
        method = payload.get("method", "")
        params = payload.get("params") or {}

        # Notifications have no id and expect no response body
        if method == "notifications/initialized":
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}, "resources": {}},
                    "serverInfo": {
                        "name": "zaricart-wolt-mcp",
                        "version": "1.0.0",
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": rpc_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {"tools": MCP_TOOLS},
            }

        if method == "resources/list":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "resources": [
                        {
                            "uri": "wolt://cache/status",
                            "name": "Wolt Local JSON Cache Stats",
                            "mimeType": "application/json",
                        }
                    ]
                },
            }

        if method == "resources/read":
            uri = params.get("uri")
            if uri == "wolt://cache/status":
                stats = await self.cache.stats()
                return {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "contents": [
                            {
                                "uri": uri,
                                "mimeType": "application/json",
                                "text": json.dumps(stats, ensure_ascii=False, indent=2),
                            }
                        ]
                    },
                }
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {"code": -32602, "message": f"Unknown resource URI: {uri}"},
            }

        if method == "tools/call":
            tool_name = params.get("name", "")
            args = params.get("arguments") or {}
            try:
                result_obj = await self.call_tool(tool_name, args)
                return {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    result_obj, ensure_ascii=False, indent=2
                                ),
                            }
                        ],
                        "structuredContent": result_obj,
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    async def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "wolt_search_products":
            res = await self.wolt.search_products(
                query=args["query"],
                lat=args.get("lat"),
                lon=args.get("lon"),
                limit=int(args.get("limit", 20)),
                include_malicious=args.get("include_malicious"),
                force_offline=bool(args.get("force_offline", False)),
            )
            return res.model_dump()

        if name == "wolt_search_venues":
            res = await self.wolt.search_venues(
                query=args["query"],
                lat=args.get("lat"),
                lon=args.get("lon"),
                limit=int(args.get("limit", 15)),
                force_offline=bool(args.get("force_offline", False)),
            )
            return res.model_dump()

        if name == "wolt_get_venue_menu":
            res = await self.wolt.get_venue_menu(
                venue_slug=args["venue_slug"],
                query=args.get("query"),
                limit=int(args.get("limit", 25)),
                force_offline=bool(args.get("force_offline", False)),
            )
            return res.model_dump()

        if name == "ucp_compare_stores":
            req = CompareStoresRequest(**args)
            res = await self.ucp.compare_stores(req)
            return res.model_dump()

        if name == "ucp_create_cart":
            req = CreateCartRequest(**args)
            res = await self.ucp.create_cart(req)
            return res.model_dump()

        if name == "ucp_checkout":
            req = UCPCheckoutRequest(**args)
            res = await self.ucp.checkout(req)
            return res.model_dump()

        if name == "ucp_get_order_status":
            order_id = args["order_id"]
            if args.get("advance"):
                res = self.ucp.advance_order(
                    order_id,
                    AdvanceOrderRequest(
                        simulate_defect=bool(args.get("simulate_defect", False))
                    ),
                )
            else:
                res = self.ucp.get_order(order_id)
                if not res:
                    raise KeyError(f"Order '{order_id}' not found")
            return res.model_dump()

        if name == "merchant_cache_status":
            return await self.cache.stats()

        raise ValueError(f"Unknown MCP tool: {name}")


async def run_stdio_server() -> None:
    """Run MCP server over stdin/stdout (newline-delimited JSON-RPC 2.0)."""
    cache = JsonDiskCache(settings.cache_file, settings.cache_ttl_sec)
    wolt = WoltClient(cache)
    ucp = UCPService(wolt, cache)
    mcp = MerchantMCPServer(cache, wolt, ucp)

    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue

        resp = await mcp.handle_rpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    asyncio.run(run_stdio_server())
