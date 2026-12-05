from __future__ import annotations

from typing import Any

import httpx

from agent.config import settings


class AgentStoreAndPolicyClient:
    """HTTP client for Agent -> Store (Merchant) & Policy (Guard) ONLY.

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
        kw: dict[str, Any] = {"base_url": self.merchant_base_url, "timeout": 12.0}
        if self.merchant_transport is not None:
            kw["transport"] = self.merchant_transport
        return httpx.AsyncClient(**kw)

    def _policy_client(self) -> httpx.AsyncClient:
        kw: dict[str, Any] = {"base_url": self.policy_base_url, "timeout": 15.0}
        if self.policy_transport is not None:
            kw["transport"] = self.policy_transport
        return httpx.AsyncClient(**kw)

    # --- Merchant (Untrusted input -> must pass through QuarantineExtractor) ---
    async def search_products(
        self,
        query: str,
        *,
        limit: int = 12,
        include_malicious: bool = False,
        force_offline: bool = False,
    ) -> dict[str, Any]:
        async with self._merchant_client() as client:
            resp = await client.get(
                "/wolt/search",
                params={
                    "q": query,
                    "limit": limit,
                    "include_malicious": str(include_malicious).lower(),
                    "force_offline": str(force_offline).lower(),
                },
            )
            resp.raise_for_status()
            return resp.json()

    async def compare_stores(
        self, queries: list[str], *, include_malicious: bool = False
    ) -> dict[str, Any]:
        async with self._merchant_client() as client:
            resp = await client.post(
                "/ucp/compare",
                json={"queries": queries, "include_malicious": include_malicious},
            )
            resp.raise_for_status()
            return resp.json()

    async def create_cart(
        self,
        *,
        merchant_id: str | None,
        venue_slug: str | None,
        items: list[dict[str, Any]],
        delivery_address: str,
    ) -> dict[str, Any]:
        async with self._merchant_client() as client:
            resp = await client.post(
                "/ucp/carts",
                json={
                    "merchant_id": merchant_id,
                    "venue_slug": venue_slug,
                    "items": items,
                    "delivery_address": delivery_address,
                    "currency": "GEL",
                },
            )
            resp.raise_for_status()
            return resp.json()

    async def get_order_status(self, order_id: str) -> dict[str, Any]:
        async with self._merchant_client() as client:
            resp = await client.get(f"/ucp/orders/{order_id}")
            resp.raise_for_status()
            return resp.json()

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
                # Standalone Guard without monolith orchestrator: authorize only (no payment direct call)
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
