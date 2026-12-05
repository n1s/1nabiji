from __future__ import annotations

import uuid
from typing import Any

import httpx

from agent.config import settings

def _internal_auth_headers() -> dict[str, str]:
    """Credentials for in-process ASGI calls when the access guard is enabled.

    The monolith talks to itself through httpx.ASGITransport (http://monolith.local),
    which still runs the middleware stack — so internal calls need the same
    Authorization header an external client would send. Derived from env at call
    time so tests and deployments stay in sync.
    """
    import base64 as _b64
    import os as _os

    user = _os.getenv("BASIC_AUTH_USER", "")
    password = _os.getenv("FRONT_PASS", "") or _os.getenv("BASIC_AUTH_PASS", "")
    if not (user and password):
        return {}
    token = _b64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}



class AgentStoreAndPolicyClient:
    """MCP JSON-RPC 2.0 + REST client for Agent -> Store (Merchant) & Policy (Guard) ONLY.

    HARD INVARIANT: Agent NEVER imports or calls Payment directly.
    """

    def __init__(
        self,
        *,
        merchant_base_url: str | None = None,
        policy_base_url: str | None = None,
        merchant_transport: httpx.AsyncBaseTransport | None = None,
        policy_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.merchant_base_url = (merchant_base_url or settings.merchant_base_url).rstrip("/")
        self.policy_base_url = (policy_base_url or settings.policy_base_url).rstrip("/")
        self.merchant_transport = merchant_transport
        self.policy_transport = policy_transport

    def _merchant_client(self) -> httpx.AsyncClient:
        kw: dict[str, Any] = {"base_url": self.merchant_base_url, "timeout": 12.0, "headers": _internal_auth_headers()}
        if self.merchant_transport is not None:
            kw["transport"] = self.merchant_transport
        return httpx.AsyncClient(**kw)

    def _policy_client(self) -> httpx.AsyncClient:
        kw: dict[str, Any] = {"base_url": self.policy_base_url, "timeout": 15.0, "headers": _internal_auth_headers()}
        if self.policy_transport is not None:
            kw["transport"] = self.policy_transport
        return httpx.AsyncClient(**kw)

    # --- Merchant via MCP JSON-RPC 2.0 (`POST /mcp`) ---
    async def call_mcp_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        rpc_payload = {
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex[:8],
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        async with self._merchant_client() as client:
            resp = await client.post("/mcp", json=rpc_payload)
            resp.raise_for_status()
            body = resp.json()
        if "error" in body and body["error"]:
            raise RuntimeError(f"MCP error: {body['error']}")
        result = body.get("result") or {}
        if result.get("isError"):
            txt = ((result.get("content") or [{}])[0]).get("text", "MCP tool error")
            raise RuntimeError(str(txt))
        return dict(result.get("structuredContent") or {})

    async def search_products(
        self,
        query: str,
        *,
        limit: int = 12,
        include_malicious: bool = False,
        force_offline: bool = False,
    ) -> dict[str, Any]:
        return await self.call_mcp_tool(
            "wolt_search_products",
            {
                "query": query,
                "limit": limit,
                "include_malicious": include_malicious,
                "force_offline": force_offline,
            },
        )

    async def compare_stores(
        self,
        queries: list[str],
        *,
        include_malicious: bool = False,
        price_prefs: list[str] | None = None,
        excluded_modifiers: list[list[str]] | None = None,
        merchants: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "queries": queries,
            "include_malicious": include_malicious,
        }
        if price_prefs is not None:
            payload["price_prefs"] = price_prefs
        if excluded_modifiers is not None:
            payload["excluded_modifiers"] = excluded_modifiers
        if merchants is not None:
            payload["merchants"] = merchants
        return await self.call_mcp_tool("ucp_compare_stores", payload)

    async def create_cart(
        self,
        *,
        merchant_id: str | None,
        venue_slug: str | None,
        items: list[dict[str, Any]],
        delivery_address: str,
    ) -> dict[str, Any]:
        return await self.call_mcp_tool(
            "ucp_create_cart",
            {
                "merchant_id": merchant_id,
                "venue_slug": venue_slug,
                "items": items,
                "delivery_address": delivery_address,
            },
        )

    async def get_order_status(self, order_id: str) -> dict[str, Any]:
        return await self.call_mcp_tool("ucp_get_order_status", {"order_id": order_id})

    # --- Policy / Guard ONLY (never Payment directly) ---
    async def create_mandate(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with self._policy_client() as client:
            resp = await client.post("/guard/mandates", json=payload)
            resp.raise_for_status()
            return resp.json()

    async def get_mandate(self, mandate_id: str) -> dict[str, Any] | None:
        async with self._policy_client() as client:
            resp = await client.get(f"/guard/mandates/{mandate_id}")
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.json()

    async def get_fx(self) -> dict[str, Any]:
        async with self._policy_client() as client:
            resp = await client.get("/guard/fx")
            resp.raise_for_status()
            return resp.json()

    async def sign_voice_intent(
        self, cart_id: str, cart_hash: str, confirmed_text: str = "დიახ"
    ) -> dict[str, Any]:
        async with self._policy_client() as client:
            resp = await client.post(
                "/guard/voice-intent/sign",
                json={
                    "cart_id": cart_id,
                    "cart_hash": cart_hash,
                    "confirmed_text": confirmed_text,
                    "method": "voice_readback_confirm",
                },
            )
            resp.raise_for_status()
            return resp.json()

    async def evaluate_and_execute_payment(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Submit payment intent to Policy Orchestrator (falls back to Guard authorize if standalone)."""
        async with self._policy_client() as client:
            resp = await client.post("/policy/evaluate-and-execute", json=payload)
            if resp.status_code == 404:
                g_resp = await client.post("/guard/authorize/payment", json=payload)
                g_resp.raise_for_status()
                g_data = g_resp.json()
                return {
                    "decision": g_data.get("decision"),
                    "reason": g_data.get("reason"),
                    "guard_response": g_data,
                    "payment": None,
                }
            resp.raise_for_status()
            return resp.json()

    async def evaluate_and_execute_refund(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with self._policy_client() as client:
            resp = await client.post("/policy/evaluate-and-execute-refund", json=payload)
            if resp.status_code == 404:
                g_resp = await client.post("/guard/authorize/refund", json=payload)
                g_resp.raise_for_status()
                g_data = g_resp.json()
                return {
                    "decision": g_data.get("decision"),
                    "reason": g_data.get("reason"),
                    "guard_response": g_data,
                    "refund": None,
                }
            resp.raise_for_status()
            return resp.json()
