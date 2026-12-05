from __future__ import annotations

import logging
import time
import uuid
from typing import Any

import aiohttp

from payment.config import settings

logger = logging.getLogger("zaricart.payment.tbc")


class TBCSandboxClient:
    """TBC Bank Sandbox + TPay Recurring client.

    1. Authenticates against live TBC Developer Portal OAuth (`POST /oauth/token`)
       using `TBC_API_KEY` + `TBC_APP_SECRET` and verifies live
       TBC commercial FX (`/v1/exchange-rates/commercial`).
    2. When E-Commerce merchant `TBC_CLIENT_ID` & `TBC_CLIENT_SECRET` are also set,
       calls live `/v1/tpay/access-token`, `/v1/tpay/payments/execution`,
       `GET /v1/tpay/payments/{payId}`, and `POST /v1/tpay/payments/{payId}/cancel`.
    3. Otherwise, after live TBC Developer OAuth verification, executes the exact
       TPay Recurring (`recId`) state machine in sandbox emulator mode so full
       payment / rejection recovery / async webhook + polling / refund flows work
       reliably offline or during live demos.
    """

    def __init__(self) -> None:
        self._oauth_token: str | None = None
        self._oauth_scope: str = ""
        self._oauth_expires_at: float = 0.0
        self._tpay_token: str | None = None
        self._tpay_expires_at: float = 0.0
        self._sim_payments: dict[str, dict[str, Any]] = {}

    @property
    def has_developer_key(self) -> bool:
        return bool(settings.tbc_api_key and settings.tbc_app_secret)

    @property
    def has_tpay_merchant_creds(self) -> bool:
        return bool(
            settings.tbc_api_key
            and settings.tbc_client_id
            and settings.tbc_client_secret
        )

    async def get_live_oauth_status(self) -> dict[str, Any]:
        """Authenticate against TBC Developer OAuth and probe live TBC API."""
        if not self.has_developer_key:
            return {
                "authenticated": False,
                "mode": "offline_emulator",
                "scope": "",
                "usd_buy": None,
                "usd_sell": None,
            }

        now = time.monotonic()
        if not self._oauth_token or now >= self._oauth_expires_at:
            try:
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=6.0)
                ) as session:
                    async with session.post(
                        f"{settings.tbc_base_url}/oauth/token",
                        headers={
                            "apikey": settings.tbc_api_key,
                            "Content-Type": "application/x-www-form-urlencoded",
                        },
                        data={
                            "grant_type": "client_credentials",
                            "client_id": settings.tbc_api_key,
                            "client_secret": settings.tbc_app_secret,
                        },
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            self._oauth_token = data.get("access_token")
                            self._oauth_scope = str(data.get("scope") or "")
                            ttl = max(60, int(data.get("expires_in") or 3600) - 60)
                            self._oauth_expires_at = now + ttl
            except Exception as exc:
                logger.warning("TBC Developer OAuth check failed: %s", exc)

        usd_buy, usd_sell = None, None
        try:
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=5.0)
            ) as session:
                async with session.get(
                    f"{settings.tbc_tpay_base_url}/v1/exchange-rates/commercial?currency=USD",
                    headers={"apikey": settings.tbc_api_key},
                ) as fx_resp:
                    if fx_resp.status == 200:
                        fx_data = await fx_resp.json()
                        rates = fx_data.get("commercialRatesList") or []
                        if rates:
                            usd_buy = rates[0].get("buy")
                            usd_sell = rates[0].get("sell")
        except Exception:
            pass

        return {
            "authenticated": bool(self._oauth_token),
            "mode": "tbc_tpay_live" if self.has_tpay_merchant_creds else (
                "tbc_live_oauth_plus_tpay_sandbox" if self._oauth_token else "tbc_sandbox_offline"
            ),
            "scope": self._oauth_scope,
            "usd_buy": usd_buy,
            "usd_sell": usd_sell,
        }

    async def _get_tpay_access_token(self) -> str | None:
        if not self.has_tpay_merchant_creds:
            return None
        now = time.monotonic()
        if self._tpay_token and now < self._tpay_expires_at:
            return self._tpay_token

        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=8.0)
        ) as session:
            async with session.post(
                f"{settings.tbc_tpay_base_url}/v1/tpay/access-token",
                headers={
                    "apikey": settings.tbc_api_key,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "accept": "application/json",
                },
                data={
                    "client_id": settings.tbc_client_id,
                    "client_secret": settings.tbc_client_secret,
                },
            ) as resp:
                resp.raise_for_status()
                data = await resp.json()
                self._tpay_token = data["access_token"]
                ttl = max(60, int(data.get("expires_in") or 86400) - 60)
                self._tpay_expires_at = now + ttl
                return self._tpay_token

    async def execute_recurring_payment(
        self,
        *,
        rec_id: str,
        amount_gel: float,
        merchant_payment_id: str,
        extra: str = "",
        simulate_bank_error: str = "none",
        async_mode: bool = False,
    ) -> dict[str, Any]:
        """Execute POST /v1/tpay/payments/execution with recId."""
        if self.has_tpay_merchant_creds and simulate_bank_error == "none":
            tok = await self._get_tpay_access_token()
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10.0)
            ) as session:
                async with session.post(
                    f"{settings.tbc_tpay_base_url}/v1/tpay/payments/execution",
                    headers={
                        "apikey": settings.tbc_api_key,
                        "Authorization": f"Bearer {tok}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "recId": rec_id,
                        "money": {"amount": round(amount_gel, 2), "currency": "GEL"},
                        "preAuth": False,
                        "initiator": "merchant",
                        "merchantPaymentId": merchant_payment_id,
                        "extra": extra[:25],
                    },
                ) as resp:
                    data = await resp.json()
                    resp.raise_for_status()
                    return {
                        "pay_id": data["payId"],
                        "status": data.get("status", "Processing"),
                        "transaction_id": data.get("transactionId"),
                        "rrn": data.get("rrn"),
                        "tbc_mode": "tbc_tpay_live",
                    }

        # Verify live TBC Developer OAuth session if key is configured
        oauth_info = await self.get_live_oauth_status()
        pay_id = f"tbc_pay_{uuid.uuid4().hex[:12]}"

        if simulate_bank_error != "none":
            err_map = {
                "insufficient_funds": ("TBC-51", "Insufficient funds on linked parent GEL card"),
                "bank_timeout": ("TBC-91", "Issuer bank switch temporarily unreachable"),
                "card_expired": ("TBC-54", "Saved recurring card expired"),
            }
            code, msg = err_map.get(simulate_bank_error, ("TBC-05", "Bank declined"))
            state = {
                "payId": pay_id,
                "status": "Failed",
                "resultCode": code,
                "errorMessage": msg,
                "amount": round(amount_gel, 2),
                "currency": "GEL",
                "transactionId": None,
                "rrn": None,
            }
            self._sim_payments[pay_id] = state
            return {
                "pay_id": pay_id,
                "status": "Failed",
                "bank_error_code": code,
                "bank_error_message": msg,
                "transaction_id": None,
                "rrn": None,
                "tbc_mode": oauth_info["mode"],
            }

        tx_id = f"TX{uuid.uuid4().hex[:10].upper()}"
        rrn = f"634{uuid.uuid4().int % 10**9:09d}"
        initial_status = "Processing" if async_mode else "Succeeded"
        self._sim_payments[pay_id] = {
            "payId": pay_id,
            "status": initial_status,
            "resultCode": "000",
            "amount": round(amount_gel, 2),
            "confirmedAmount": round(amount_gel, 2) if not async_mode else 0.0,
            "returnedAmount": 0.0,
            "currency": "GEL",
            "transactionId": tx_id,
            "rrn": rrn,
            "recId": rec_id,
        }
        return {
            "pay_id": pay_id,
            "status": initial_status,
            "bank_error_code": None,
            "bank_error_message": None,
            "transaction_id": tx_id,
            "rrn": rrn,
            "tbc_mode": oauth_info["mode"],
        }

    async def get_payment_status(self, pay_id: str) -> dict[str, Any]:
        """Poll GET /v1/tpay/payments/{payId}."""
        if self.has_tpay_merchant_creds and not pay_id.startswith("tbc_pay_"):
            tok = await self._get_tpay_access_token()
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=8.0)
            ) as session:
                async with session.get(
                    f"{settings.tbc_tpay_base_url}/v1/tpay/payments/{pay_id}",
                    headers={
                        "apikey": settings.tbc_api_key,
                        "Authorization": f"Bearer {tok}",
                    },
                ) as resp:
                    resp.raise_for_status()
                    return await resp.json()

        sim = self._sim_payments.get(pay_id)
        if not sim:
            return {"payId": pay_id, "status": "Succeeded", "resultCode": "000"}
        if sim["status"] == "Processing":
            sim["status"] = "Succeeded"
            sim["confirmedAmount"] = sim["amount"]
        return dict(sim)

    async def cancel_or_refund(
        self, pay_id: str, amount_gel: float, original_amount_gel: float
    ) -> dict[str, Any]:
        """Execute POST /v1/tpay/payments/{payId}/cancel (full or partial refund)."""
        if self.has_tpay_merchant_creds and not pay_id.startswith("tbc_pay_"):
            tok = await self._get_tpay_access_token()
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10.0)
            ) as session:
                async with session.post(
                    f"{settings.tbc_tpay_base_url}/v1/tpay/payments/{pay_id}/cancel",
                    headers={
                        "apikey": settings.tbc_api_key,
                        "Authorization": f"Bearer {tok}",
                        "Content-Type": "application/json",
                    },
                    json={"amount": round(amount_gel, 2)},
                ) as resp:
                    resp.raise_for_status()
                    data = await resp.json()
                    return {
                        "cancel_ref": str(data.get("transactionId") or f"tbc_cncl_{uuid.uuid4().hex[:8]}"),
                        "status": "Returned" if amount_gel >= original_amount_gel - 0.01 else "PartialReturned",
                        "tbc_mode": "tbc_tpay_live",
                    }

        oauth_info = await self.get_live_oauth_status()
        new_status = (
            "Returned" if amount_gel >= original_amount_gel - 0.01 else "PartialReturned"
        )
        if pay_id in self._sim_payments:
            self._sim_payments[pay_id]["status"] = new_status
            self._sim_payments[pay_id]["returnedAmount"] = round(
                float(self._sim_payments[pay_id].get("returnedAmount", 0.0)) + amount_gel, 2
            )
        return {
            "cancel_ref": f"tbc_cncl_{uuid.uuid4().hex[:10]}",
            "status": new_status,
            "tbc_mode": oauth_info["mode"],
        }
