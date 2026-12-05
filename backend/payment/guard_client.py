from __future__ import annotations

from typing import Any

import httpx

from payment.config import settings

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



class GuardAndMerchantClient:
    """Async client verifying Guard Ed25519 tokens and syncing Merchant checkout."""

    def __init__(
        self,
        guard_base_url: str | None = None,
        merchant_base_url: str | None = None,
        guard_transport: httpx.AsyncBaseTransport | None = None,
        merchant_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.guard_base_url = (guard_base_url or settings.guard_base_url).rstrip("/")
        self.merchant_base_url = (merchant_base_url or settings.merchant_base_url).rstrip("/")
        self.guard_transport = guard_transport
        self.merchant_transport = merchant_transport

    def _guard_client(self) -> httpx.AsyncClient:
        kw: dict[str, Any] = {"base_url": self.guard_base_url, "timeout": 8.0, "headers": _internal_auth_headers()}
        if self.guard_transport is not None:
            kw["transport"] = self.guard_transport
        return httpx.AsyncClient(**kw)

    def _merchant_client(self) -> httpx.AsyncClient:
        kw: dict[str, Any] = {"base_url": self.merchant_base_url, "timeout": 8.0, "headers": _internal_auth_headers()}
        if self.merchant_transport is not None:
            kw["transport"] = self.merchant_transport
        return httpx.AsyncClient(**kw)

    async def get_guard_public_keys(self) -> dict[str, str]:
        async with self._guard_client() as client:
            resp = await client.get("/guard/keys")
            resp.raise_for_status()
            return resp.json()

    async def verify_and_consume_payment_token(
        self, payment_token: dict[str, Any], consume: bool = True
    ) -> tuple[bool, str]:
        async with self._guard_client() as client:
            resp = await client.post(
                "/guard/tokens/payment/verify",
                json={"payment_token": payment_token, "consume": consume},
            )
            resp.raise_for_status()
            data = resp.json()
            return bool(data.get("valid", False)), str(data.get("reason") or "unknown")

    async def verify_and_consume_refund_token(
        self, refund_token: dict[str, Any], consume: bool = True
    ) -> tuple[bool, str]:
        async with self._guard_client() as client:
            resp = await client.post(
                "/guard/tokens/refund/verify",
                json={"refund_token": refund_token, "consume": consume},
            )
            resp.raise_for_status()
            data = resp.json()
            return bool(data.get("valid", False)), str(data.get("reason") or "unknown")

    async def sync_merchant_checkout(
        self,
        *,
        cart_id: str,
        cart_hash: str,
        payment_rail: str,
        guard_token_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        async with self._merchant_client() as client:
            resp = await client.post(
                "/ucp/checkout",
                json={
                    "cart_id": cart_id,
                    "cart_hash": cart_hash,
                    "payment_rail": payment_rail,
                    "payment_token": guard_token_id,
                    "idempotency_key": idempotency_key,
                },
            )
            resp.raise_for_status()
            return resp.json()
