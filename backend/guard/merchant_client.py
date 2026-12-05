from __future__ import annotations

from typing import Any

import httpx

from guard.config import settings


class MerchantVerificationClient:
    """Independent HTTP client so Guard fetches canonical prices directly from Merchant."""

    def __init__(
        self,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or settings.merchant_base_url).rstrip("/")
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {
            "base_url": self.base_url,
            "timeout": 8.0,
        }
        if self.transport is not None:
            kwargs["transport"] = self.transport
        return httpx.AsyncClient(**kwargs)

    async def get_cart(self, cart_id: str) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.get(f"/ucp/carts/{cart_id}")
            if resp.status_code == 404:
                raise KeyError(f"Merchant cart '{cart_id}' not found")
            resp.raise_for_status()
            return resp.json()

    async def verify_cart_prices(self, cart_id: str) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.post(
                "/ucp/prices/verify", json={"cart_id": cart_id, "items": []}
            )
            resp.raise_for_status()
            return resp.json()
