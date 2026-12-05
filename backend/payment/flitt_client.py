from __future__ import annotations

import logging
from hashlib import sha1
from typing import Any

import aiohttp

from payment.config import settings

logger = logging.getLogger("zaricart.payment.flitt")


def build_flitt_signature(secret_key: str, params: dict[str, Any]) -> str:
    """Flitt SHA-1 request/callback signature: sha1(secret|sorted_non_empty_values)."""
    parts = [secret_key]
    for key in sorted(params.keys()):
        if key in ("signature", "response_signature_string"):
            continue
        val = params[key]
        if val is None or val == "":
            continue
        parts.append(str(val))
    return sha1("|".join(parts).encode("utf-8")).hexdigest()


def verify_flitt_signature(secret_key: str, payload: dict[str, Any]) -> bool:
    sig = str(payload.get("signature") or "")
    if not sig:
        return False
    expected = build_flitt_signature(secret_key, payload)
    return sig.lower() == expected.lower()


def map_flitt_status_to_internal(flitt_status: str) -> str:
    s = (flitt_status or "").strip().lower()
    if s == "approved":
        return "Succeeded"
    if s in ("created", "processing"):
        return "Processing"
    if s == "reversed":
        return "Returned"
    if s in ("declined", "expired"):
        return "Failed"
    return "Processing"


class FlittGatewayClient:
    """Live Georgian Flitt Payment API client (checkout URL, recurring rectoken, status, reverse)."""

    def __init__(self) -> None:
        pass

    @property
    def is_configured(self) -> bool:
        return bool(
            settings.flitt_enabled
            and settings.flitt_merchant_id
            and settings.flitt_secret_key
        )

    async def _post(self, endpoint: str, req_params: dict[str, Any]) -> dict[str, Any]:
        payload = dict(req_params)
        payload["merchant_id"] = int(settings.flitt_merchant_id)
        payload["signature"] = build_flitt_signature(settings.flitt_secret_key, payload)

        url = f"{settings.flitt_base_url}{endpoint}"
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=12.0)
        ) as session:
            async with session.post(url, json={"request": payload}) as resp:
                data = await resp.json(content_type=None)
                resp.raise_for_status()
        body = data.get("response") or data
        if body.get("response_status") == "failure":
            raise RuntimeError(
                f"Flitt error {body.get('error_code')}: {body.get('error_message')}"
            )
        return body

    async def execute_recurring(
        self,
        *,
        order_id: str,
        amount_tetri: int,
        rectoken: str,
        order_desc: str,
        currency: str = "GEL",
    ) -> dict[str, Any]:
        return await self._post(
            "/api/recurring/",
            {
                "order_id": order_id,
                "order_desc": order_desc[:1024],
                "currency": currency,
                "amount": int(amount_tetri),
                "rectoken": rectoken,
            },
        )

    async def create_checkout_url(
        self,
        *,
        order_id: str,
        amount_tetri: int,
        order_desc: str,
        currency: str = "GEL",
        callback_url: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "order_id": order_id,
            "order_desc": order_desc[:1024],
            "currency": currency,
            "amount": int(amount_tetri),
            "required_rectoken": "Y",
        }
        if callback_url:
            params["server_callback_url"] = callback_url
        return await self._post("/api/checkout/url", params)

    async def get_order_status(self, order_id: str) -> dict[str, Any]:
        return await self._post(
            "/api/status/order_id",
            {
                "order_id": order_id,
                "version": "1.0.1",
            },
        )

    async def reverse_order(
        self,
        *,
        order_id: str,
        amount_tetri: int,
        reverse_id: str = "",
        comment: str = "ZariCart Guard-approved refund",
        currency: str = "GEL",
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "order_id": order_id,
            "amount": int(amount_tetri),
            "currency": currency,
            "comment": comment[:1024],
        }
        if reverse_id:
            params["reverse_id"] = reverse_id[:50]
        return await self._post("/api/reverse/order_id", params)
