from __future__ import annotations

import logging
import time
import uuid
from typing import Any

import aiohttp

from payment.config import settings
from payment.flitt_client import FlittGatewayClient, map_flitt_status_to_internal

logger = logging.getLogger("zaricart.payment.tbc")


class TBCSandboxClient:
    """TBC Bank Sandbox + Live Georgian Flitt Gateway (GEL) client.

    Priority order for execution:
    1. Live TBC TPay E-Commerce (`TBC_CLIENT_ID` + `TBC_CLIENT_SECRET`).
    2. Live Georgian Flitt Payment Gateway (`FLITT_ENABLED=true`, `pay.flitt.com`, GEL)
       with live TBC Developer OAuth + commercial FX verification.
    3. Stateful local TPay sandbox fallback (if Flitt is disabled or offline).
    """

    def __init__(self, flitt: FlittGatewayClient | None = None) -> None:
        self.flitt = flitt or FlittGatewayClient()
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
        checkout_mode: str = "recurring",
        flitt_rectoken: str | None = None,
    ) -> dict[str, Any]:
        """Execute payment via TBC TPay E-Commerce, Live Flitt Gateway (GEL), or sandbox fallback."""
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

        if simulate_bank_error != "none":
            pay_id = f"tbc_pay_{uuid.uuid4().hex[:12]}"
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

        # Priority 2: Live Georgian Flitt Payment Gateway (GEL, real HTTP API on pay.flitt.com)
        if self.flitt.is_configured:
            amount_tetri = max(1, int(round(amount_gel * 100)))
            desc = f"ZariCart {extra or merchant_payment_id}"
            try:
                if checkout_mode == "hosted_url":
                    flitt_res = await self.flitt.create_checkout_url(
                        order_id=merchant_payment_id,
                        amount_tetri=amount_tetri,
                        order_desc=desc,
                        currency="GEL",
                    )
                    pay_id = f"flitt_pay_{flitt_res['payment_id']}"
                    return {
                        "pay_id": pay_id,
                        "status": "Processing",
                        "bank_error_code": None,
                        "bank_error_message": None,
                        "transaction_id": str(flitt_res["payment_id"]),
                        "rrn": None,
                        "checkout_url": flitt_res.get("checkout_url"),
                        "tbc_mode": "flitt_live_sandbox_plus_tbc_oauth",
                        "flitt_raw": flitt_res,
                    }

                rectoken = (flitt_rectoken or settings.flitt_default_rectoken).strip()
                flitt_res = await self.flitt.execute_recurring(
                    order_id=merchant_payment_id,
                    amount_tetri=amount_tetri,
                    rectoken=rectoken,
                    order_desc=desc,
                    currency="GEL",
                )
                mapped_status = map_flitt_status_to_internal(
                    str(flitt_res.get("order_status") or "approved")
                )
                pay_id = f"flitt_pay_{flitt_res['payment_id']}"
                tx_id = str(flitt_res.get("payment_id") or "")
                rrn = str(flitt_res.get("rrn") or "") or None
                err_code = str(flitt_res.get("response_code") or "") or None
                err_msg = str(flitt_res.get("response_description") or "") or None
                return {
                    "pay_id": pay_id,
                    "status": mapped_status,
                    "bank_error_code": err_code if mapped_status == "Failed" else None,
                    "bank_error_message": err_msg if mapped_status == "Failed" else None,
                    "transaction_id": tx_id,
                    "rrn": rrn,
                    "checkout_url": None,
                    "tbc_mode": "flitt_live_sandbox_plus_tbc_oauth",
                    "flitt_raw": flitt_res,
                }
            except Exception as exc:
                logger.warning("Flitt gateway call failed, falling back to local sandbox: %s", exc)

        # Priority 3: Local TPay sandbox fallback
        pay_id = f"tbc_pay_{uuid.uuid4().hex[:12]}"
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
            "checkout_url": None,
            "tbc_mode": oauth_info["mode"],
        }

    async def get_payment_status(
        self, pay_id: str, *, order_id: str | None = None
    ) -> dict[str, Any]:
        """Poll Flitt /api/status/order_id, TBC /v1/tpay/payments/{payId}, or local sandbox."""
        if pay_id.startswith("flitt_pay_") and self.flitt.is_configured and order_id:
            flitt_state = await self.flitt.get_order_status(order_id)
            mapped = map_flitt_status_to_internal(
                str(flitt_state.get("order_status") or "created")
            )
            return {
                "payId": pay_id,
                "status": mapped,
                "transactionId": str(flitt_state.get("payment_id") or "") or None,
                "rrn": str(flitt_state.get("rrn") or "") or None,
                "flitt_order_status": flitt_state.get("order_status"),
            }

        if (
            self.has_tpay_merchant_creds
            and not pay_id.startswith("tbc_pay_")
            and not pay_id.startswith("flitt_pay_")
        ):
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
        self,
        pay_id: str,
        amount_gel: float,
        original_amount_gel: float,
        *,
        order_id: str | None = None,
        reverse_id: str = "",
        reason: str = "ZariCart Guard-approved refund",
    ) -> dict[str, Any]:
        """Execute live Flitt /api/reverse/order_id, TBC /cancel, or local sandbox refund."""
        new_status = (
            "Returned" if amount_gel >= original_amount_gel - 0.01 else "PartialReturned"
        )

        if pay_id.startswith("flitt_pay_") and self.flitt.is_configured and order_id:
            flitt_rev = await self.flitt.reverse_order(
                order_id=order_id,
                amount_tetri=max(1, int(round(amount_gel * 100))),
                reverse_id=reverse_id,
                comment=reason,
                currency="GEL",
            )
            return {
                "cancel_ref": str(
                    flitt_rev.get("transaction_id") or f"flitt_rev_{uuid.uuid4().hex[:8]}"
                ),
                "status": new_status,
                "tbc_mode": "flitt_live_sandbox_plus_tbc_oauth",
                "flitt_raw": flitt_rev,
            }

        if (
            self.has_tpay_merchant_creds
            and not pay_id.startswith("tbc_pay_")
            and not pay_id.startswith("flitt_pay_")
        ):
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
                        "cancel_ref": str(
                            data.get("transactionId") or f"tbc_cncl_{uuid.uuid4().hex[:8]}"
                        ),
                        "status": new_status,
                        "tbc_mode": "tbc_tpay_live",
                    }

        oauth_info = await self.get_live_oauth_status()
        if pay_id in self._sim_payments:
            self._sim_payments[pay_id]["status"] = new_status
            self._sim_payments[pay_id]["returnedAmount"] = round(
                float(self._sim_payments[pay_id].get("returnedAmount", 0.0)) + amount_gel,
                2,
            )
        return {
            "cancel_ref": f"tbc_cncl_{uuid.uuid4().hex[:10]}",
            "status": new_status,
            "tbc_mode": oauth_info["mode"],
        }
