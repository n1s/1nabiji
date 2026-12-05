from __future__ import annotations

from typing import Any

import httpx

from guard.config import settings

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
            "headers": _internal_auth_headers(),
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
