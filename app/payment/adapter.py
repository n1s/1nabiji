from __future__ import annotations

from typing import Any, Protocol

import httpx

from payment import main as payment_main


class PaymentProvider(Protocol):
    """PRD §4 Module C payment interface — invoked ONLY by `app.policy`."""

    async def create_payment(
        self,
        *,
        payment_token: dict[str, Any],
        idempotency_key: str,
        rec_id: str | None = None,
        checkout_mode: str = "recurring",
        simulate_bank_error: str = "none",
        sync_merchant_checkout: bool = True,
    ) -> dict[str, Any]: ...

    async def handle_callback(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    async def refund_payment(
        self,
        *,
        refund_token: dict[str, Any],
        idempotency_key: str,
        original_pay_id: str,
        amount_gel: float,
        reason: str,
    ) -> dict[str, Any]: ...


class FlittTBCPaymentAdapter:
    """Adapter over `payment` service (Live Flitt GEL + TBC Sandbox + Mock fallback)."""

    def __init__(
        self,
        *,
        payment_base_url: str = "http://payment.local",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.payment_base_url = payment_base_url.rstrip("/")
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        tr = self.transport or httpx.ASGITransport(app=payment_main.app)
        return httpx.AsyncClient(base_url=self.payment_base_url, transport=tr, timeout=20.0)

    async def create_payment(
        self,
        *,
        payment_token: dict[str, Any],
        idempotency_key: str,
        rec_id: str | None = None,
        checkout_mode: str = "recurring",
        simulate_bank_error: str = "none",
        sync_merchant_checkout: bool = True,
    ) -> dict[str, Any]:
        payload = {
            "payment_token": payment_token,
            "idempotency_key": idempotency_key,
            "rec_id": rec_id,
            "checkout_mode": checkout_mode,
            "simulate_bank_error": simulate_bank_error,
            "sync_merchant_checkout": sync_merchant_checkout,
        }
        async with self._client() as client:
            resp = await client.post("/payment/pay", json=payload)
            resp.raise_for_status()
            return resp.json()

    async def handle_callback(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.post("/payment/tbc/callback", json=payload)
            resp.raise_for_status()
            return resp.json()

    async def refund_payment(
        self,
        *,
        refund_token: dict[str, Any],
        idempotency_key: str,
        original_pay_id: str,
        amount_gel: float,
        reason: str,
    ) -> dict[str, Any]:
        payload = {
            "refund_token": refund_token,
            "idempotency_key": idempotency_key,
            "original_pay_id": original_pay_id,
            "amount_gel": amount_gel,
            "reason": reason,
        }
        async with self._client() as client:
            resp = await client.post("/payment/refund", json=payload)
            resp.raise_for_status()
            return resp.json()


payment_adapter = FlittTBCPaymentAdapter()
