from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from fastapi import HTTPException

from payment.config import settings
from payment.crypto import compute_tbc_callback_hmac, verify_ed25519_signature
from payment.flitt_client import map_flitt_status_to_internal, verify_flitt_signature
from payment.guard_client import GuardAndMerchantClient
from payment.models import (
    PayRequest,
    PayResponse,
    RecoverPaymentRequest,
    RefundExecuteRequest,
    RefundExecuteResponse,
    TBCCallbackPayload,
)
from payment.storage import PaymentDatabase
from payment.tbc_client import TBCSandboxClient
from solana_rail.delegate_view import PaymentDelegateView
from solana_rail.x402 import decode_x402_header, encode_x402_header


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


class PaymentService:
    """Stage 4 + Stage 9/10: Payment Service (TBC/Flitt GEL + Solana x402 Delegate View).

    Hard security & reliability invariants:
    - Rejects ANY payment or refund without a valid, unconsumed Ed25519 token signed by Guard.
    - Enforces `idempotency_key` deduplication (never double-charges on retries).
    - Holds ONLY `PaymentDelegateView` (`payment_delegate` keypair); NEVER holds `child_owner` private key.
    """

    def __init__(
        self,
        *,
        db: PaymentDatabase | None = None,
        tbc: TBCSandboxClient | None = None,
        clients: GuardAndMerchantClient | None = None,
        solana_delegate: PaymentDelegateView | None = None,
        solana_refund_executor: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    ) -> None:
        self.db = db or PaymentDatabase(settings.db_path, settings.default_rec_id)
        self.tbc = tbc or TBCSandboxClient()
        self.clients = clients or GuardAndMerchantClient()
        self.solana_delegate = solana_delegate or PaymentDelegateView()
        self.solana_refund_executor = solana_refund_executor
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def _row_to_pay_response(self, row: dict[str, Any], *, replayed: bool = False) -> PayResponse:
        mc = json.loads(row["merchant_checkout_json"]) if row.get("merchant_checkout_json") else None
        trace = json.loads(row["x402_trace_json"]) if row.get("x402_trace_json") else []
        return PayResponse(
            pay_id=row["pay_id"],
            order_id=row["order_id"],
            cart_id=row["cart_id"],
            mandate_id=row["mandate_id"],
            guard_token_id=row["guard_token_id"],
            idempotency_key=row["idempotency_key"],
            idempotent_replay=replayed,
            status=row["status"],
            payment_rail=row.get("payment_rail") or "tbc_sandbox_gel",
            amount_gel=float(row["amount_gel"]),
            amount_tetri=int(row["amount_tetri"]),
            amount_usdc=float(row["amount_usdc"]) if row.get("amount_usdc") is not None else None,
            rec_id=row["rec_id"],
            tbc_mode=row["tbc_mode"],
            tbc_transaction_id=row.get("tbc_transaction_id"),
            tbc_rrn=row.get("tbc_rrn"),
            checkout_url=row.get("checkout_url"),
            solana_tx_sig=row.get("solana_tx_sig"),
            solana_explorer_url=row.get("solana_explorer_url"),
            solana_memo=row.get("solana_memo"),
            x402_trace=trace,
            bank_error_code=row.get("bank_error_code"),
            recovery_hint=row.get("recovery_hint"),
            callback_received=bool(row.get("callback_received")),
            poll_count=int(row.get("poll_count") or 0),
            merchant_checkout=mc,
            events=self.db.list_events(row["pay_id"]),
        )

    async def _verify_guard_payment_token(self, token_dict: dict[str, Any]) -> None:
        # 1. Local Ed25519 signature + expiry + public-key check
        if token_dict.get("token_type") != "guard_payment_token":
            raise HTTPException(status_code=403, detail="Rejected: invalid token_type (expected guard_payment_token)")

        exp = datetime.fromisoformat(str(token_dict["expires_at"]))
        if exp < _now_utc():
            raise HTTPException(status_code=403, detail="Rejected: Guard PaymentToken expired")

        if not verify_ed25519_signature(
            str(token_dict["guard_public_key"]),
            token_dict,
            str(token_dict["signature"]),
        ):
            raise HTTPException(status_code=403, detail="Rejected: invalid Guard Ed25519 token signature")

        try:
            keys = await self.clients.get_guard_public_keys()
            if token_dict["guard_public_key"] != keys.get("guard_public_key"):
                raise HTTPException(status_code=403, detail="Rejected: untrusted Guard public key")
            ok, reason = await self.clients.verify_and_consume_payment_token(token_dict, consume=True)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail=f"Guard verification service unreachable: {exc}",
            ) from exc

        if not ok:
            raise HTTPException(status_code=403, detail=f"Rejected by Guard token check: {reason}")

    async def _verify_guard_refund_token(self, token_dict: dict[str, Any]) -> None:
        if token_dict.get("token_type") != "guard_refund_token":
            raise HTTPException(status_code=403, detail="Rejected: invalid token_type (expected guard_refund_token)")

        exp = datetime.fromisoformat(str(token_dict["expires_at"]))
        if exp < _now_utc():
            raise HTTPException(status_code=403, detail="Rejected: Guard RefundToken expired")

        if not verify_ed25519_signature(
            str(token_dict["guard_public_key"]),
            token_dict,
            str(token_dict["signature"]),
        ):
            raise HTTPException(status_code=403, detail="Rejected: invalid Guard RefundToken signature")

        try:
            keys = await self.clients.get_guard_public_keys()
            if token_dict["guard_public_key"] != keys.get("guard_public_key"):
                raise HTTPException(status_code=403, detail="Rejected: untrusted Guard public key")
            ok, reason = await self.clients.verify_and_consume_refund_token(token_dict, consume=True)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail=f"Guard refund verification failed: {exc}",
            ) from exc

        if not ok:
            raise HTTPException(status_code=403, detail=f"Rejected by Guard refund token check: {reason}")

    def _schedule_async_settlement(self, pay_id: str) -> None:
        async def _worker() -> None:
            await asyncio.sleep(settings.async_settle_delay_sec)
            # Parallel fallback polling in case webhook is blocked in local/docker setup
            row = self.db.get_payment(pay_id)
            if not row or row["status"] != "Processing":
                return
            await self.poll_status(pay_id)

        task = asyncio.create_task(_worker())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _execute_solana_x402_pay(self, req: PayRequest, tok: Any) -> PayResponse:
        pay_id = f"sol_pay_{uuid.uuid4().hex[:12]}"
        order_id = req.order_id or f"ord_{uuid.uuid4().hex[:12]}"
        rec_id = req.rec_id or f"sol_del_{self.solana_delegate.keystore.delegate_address[:8]}"
        x402_trace: list[dict[str, Any]] = [
            {
                "step": "guard_ed25519_token",
                "ok": True,
                "token_id": tok.token_id,
                "amount_gel": tok.amount_gel,
                "amount_usdc": tok.amount_usdc,
                "gel_per_usd": tok.gel_per_usd,
            }
        ]

        # Step 1 of x402 V2: Challenge Merchant /ucp/checkout (expect HTTP 402 + PAYMENT-REQUIRED)
        try:
            st1, hdr1, body1 = await self.clients.checkout_x402_step(
                cart_id=tok.cart_id,
                cart_hash=tok.cart_hash,
                guard_token_id=tok.token_id,
                idempotency_key=req.idempotency_key,
                expected_usdc=tok.amount_usdc,
                gel_per_usd=tok.gel_per_usd,
                order_id=order_id,
                payment_signature=None,
            )
        except Exception as exc:
            err_msg = f"Merchant x402 challenge failed: {exc}"
            self.db.save_payment(
                {
                    "pay_id": pay_id,
                    "idempotency_key": req.idempotency_key,
                    "order_id": order_id,
                    "cart_id": tok.cart_id,
                    "mandate_id": tok.mandate_id,
                    "guard_token_id": tok.token_id,
                    "rec_id": rec_id,
                    "payment_rail": "solana_x402_escrow",
                    "amount_gel": tok.amount_gel,
                    "amount_tetri": tok.amount_tetri,
                    "amount_usdc": tok.amount_usdc,
                    "status": "Failed",
                    "tbc_mode": "solana_devnet_x402",
                    "x402_trace": x402_trace,
                    "bank_error_code": "merchant_x402_unreachable",
                    "recovery_hint": err_msg,
                    "request": req.model_dump(exclude={"payment_token"}),
                }
            )
            saved = self.db.get_payment(pay_id)
            assert saved is not None
            return self._row_to_pay_response(saved, replayed=False)

        if st1 == 402 and hdr1.get("payment-required"):
            pr = decode_x402_header(hdr1["payment-required"])
            order_id = str(pr.get("orderId") or order_id)
            pay_to_ata = str(pr["payTo"])
            escrow_owner = str(pr["escrowOwner"])
            usdc_mint = str(pr["asset"])
            amount_usdc = float(pr.get("amountUsdc") or tok.amount_usdc)
            amount_raw = int(pr["amount"])
            x402_trace.append(
                {
                    "step": "merchant_http_402",
                    "ok": True,
                    "status_code": 402,
                    "network": pr.get("network"),
                    "order_id": order_id,
                    "pay_to": pay_to_ata,
                    "amount_usdc": amount_usdc,
                }
            )
        elif st1 == 200 and body1.get("idempotent_replay"):
            # Already settled previously
            self.db.save_payment(
                {
                    "pay_id": pay_id,
                    "idempotency_key": req.idempotency_key,
                    "order_id": body1.get("order_id") or order_id,
                    "cart_id": tok.cart_id,
                    "mandate_id": tok.mandate_id,
                    "guard_token_id": tok.token_id,
                    "rec_id": rec_id,
                    "payment_rail": "solana_x402_escrow",
                    "amount_gel": tok.amount_gel,
                    "amount_tetri": tok.amount_tetri,
                    "amount_usdc": tok.amount_usdc,
                    "status": "Succeeded",
                    "tbc_mode": "solana_devnet_x402",
                    "solana_tx_sig": body1.get("solana_tx_sig"),
                    "solana_explorer_url": body1.get("solana_explorer_url"),
                    "solana_memo": body1.get("solana_memo"),
                    "x402_trace": x402_trace,
                    "merchant_checkout": body1,
                    "request": req.model_dump(exclude={"payment_token"}),
                }
            )
            saved = self.db.get_payment(pay_id)
            assert saved is not None
            return self._row_to_pay_response(saved, replayed=False)
        else:
            err_msg = f"Unexpected Merchant x402 status {st1}: {body1.get('detail') or body1}"
            x402_trace.append({"step": "merchant_http_402", "ok": False, "status_code": st1, "detail": err_msg})
            self.db.save_payment(
                {
                    "pay_id": pay_id,
                    "idempotency_key": req.idempotency_key,
                    "order_id": order_id,
                    "cart_id": tok.cart_id,
                    "mandate_id": tok.mandate_id,
                    "guard_token_id": tok.token_id,
                    "rec_id": rec_id,
                    "payment_rail": "solana_x402_escrow",
                    "amount_gel": tok.amount_gel,
                    "amount_tetri": tok.amount_tetri,
                    "amount_usdc": tok.amount_usdc,
                    "status": "Failed",
                    "tbc_mode": "solana_devnet_x402",
                    "x402_trace": x402_trace,
                    "bank_error_code": f"merchant_http_{st1}",
                    "recovery_hint": err_msg,
                    "request": req.model_dump(exclude={"payment_token"}),
                }
            )
            saved = self.db.get_payment(pay_id)
            assert saved is not None
            return self._row_to_pay_response(saved, replayed=False)

        # Step 2 of x402 V2: Execute delegated TransferChecked + SPL Memo (delegate keypair ONLY)
        latest_audit_hash = await self.clients.get_latest_audit_hash()
        exec_res = await self.solana_delegate.execute_delegated_x402_payment(
            amount_usdc=amount_usdc,
            pay_to_escrow_ata=pay_to_ata,
            escrow_owner_pubkey=escrow_owner,
            usdc_mint=usdc_mint,
            order_id=order_id,
            cart_hash=tok.cart_hash,
            latest_audit_hash=latest_audit_hash,
            amount_base_units=amount_raw,
        )
        if not exec_res.get("ok"):
            reason = str(exec_res.get("reason") or "Solana delegate execution failed")
            x402_trace.append({"step": "solana_transfer_checked_memo", "ok": False, "reason": reason})
            self.db.save_payment(
                {
                    "pay_id": pay_id,
                    "idempotency_key": req.idempotency_key,
                    "order_id": order_id,
                    "cart_id": tok.cart_id,
                    "mandate_id": tok.mandate_id,
                    "guard_token_id": tok.token_id,
                    "rec_id": rec_id,
                    "payment_rail": "solana_x402_escrow",
                    "amount_gel": tok.amount_gel,
                    "amount_tetri": tok.amount_tetri,
                    "amount_usdc": amount_usdc,
                    "status": "Failed",
                    "tbc_mode": "solana_devnet_x402",
                    "x402_trace": x402_trace,
                    "bank_error_code": exec_res.get("error_code") or "solana_failed",
                    "recovery_hint": f"{reason}. Zero USDC charged.",
                    "request": req.model_dump(exclude={"payment_token"}),
                }
            )
            self.db.append_event(pay_id, "solana_x402_failed", {"reason": reason})
            saved = self.db.get_payment(pay_id)
            assert saved is not None
            return self._row_to_pay_response(saved, replayed=False)

        tx_sig = str(exec_res["tx_sig"])
        on_chain = bool(exec_res["on_chain"])
        explorer_url = exec_res.get("explorer_url")
        memo_text = str(exec_res["memo"])
        x402_trace.append(
            {
                "step": "solana_transfer_checked_memo",
                "ok": True,
                "on_chain": on_chain,
                "tx_sig": tx_sig,
                "explorer_url": explorer_url,
                "confirm_ms": exec_res.get("confirm_ms"),
                "memo": memo_text,
            }
        )

        # Step 3 of x402 V2: Submit PAYMENT-SIGNATURE to Merchant for 5-step verification
        pay_sig_b64 = encode_x402_header(
            {
                "x402Version": 2,
                "tx_sig": tx_sig,
                "tx_b64": exec_res.get("tx_b64"),
                "on_chain": on_chain,
                "order_id": order_id,
                "cart_hash": tok.cart_hash,
                "memo": memo_text,
            }
        )
        st2, hdr2, body2 = await self.clients.checkout_x402_step(
            cart_id=tok.cart_id,
            cart_hash=tok.cart_hash,
            guard_token_id=tok.token_id,
            idempotency_key=req.idempotency_key,
            expected_usdc=amount_usdc,
            gel_per_usd=tok.gel_per_usd,
            order_id=order_id,
            payment_signature=pay_sig_b64,
        )
        if st2 == 200:
            status = "Succeeded"
            recovery_hint = None
            bank_error_code = None
            x402_trace.append(
                {
                    "step": "merchant_5step_rpc_verify",
                    "ok": True,
                    "status_code": 200,
                    "steps": body2.get("x402_verified_steps") or [],
                    "payment_response_header": bool(hdr2.get("payment-response")),
                }
            )
            mc_checkout = body2
        else:
            status = "Failed"
            bank_error_code = "x402_merchant_verification_failed"
            recovery_hint = str(body2.get("detail") or body2)
            x402_trace.append(
                {
                    "step": "merchant_5step_rpc_verify",
                    "ok": False,
                    "status_code": st2,
                    "detail": recovery_hint,
                }
            )
            mc_checkout = body2

        tbc_mode = "solana_devnet_x402" if on_chain else "solana_sim_x402"
        self.db.save_payment(
            {
                "pay_id": pay_id,
                "idempotency_key": req.idempotency_key,
                "order_id": order_id,
                "cart_id": tok.cart_id,
                "mandate_id": tok.mandate_id,
                "guard_token_id": tok.token_id,
                "rec_id": rec_id,
                "payment_rail": "solana_x402_escrow",
                "amount_gel": tok.amount_gel,
                "amount_tetri": tok.amount_tetri,
                "amount_usdc": amount_usdc,
                "status": status,
                "tbc_mode": tbc_mode,
                "tbc_transaction_id": tx_sig,
                "tbc_rrn": memo_text[:32],
                "solana_tx_sig": tx_sig,
                "solana_explorer_url": explorer_url,
                "solana_memo": memo_text,
                "x402_trace": x402_trace,
                "bank_error_code": bank_error_code,
                "recovery_hint": recovery_hint,
                "merchant_checkout": mc_checkout,
                "request": req.model_dump(exclude={"payment_token"}),
            }
        )
        self.db.append_event(
            pay_id,
            "guard_token_verified",
            {"token_id": tok.token_id, "amount_gel": tok.amount_gel, "amount_usdc": amount_usdc},
        )
        self.db.append_event(
            pay_id,
            "solana_x402_settled" if status == "Succeeded" else "solana_x402_verify_failed",
            {
                "on_chain": on_chain,
                "tx_sig": tx_sig,
                "explorer_url": explorer_url,
                "memo": memo_text,
                "status": status,
            },
        )
        saved = self.db.get_payment(pay_id)
        assert saved is not None
        return self._row_to_pay_response(saved, replayed=False)

    async def pay(self, req: PayRequest) -> PayResponse:
        # Step 1: Idempotency check (never double charge on retries)
        existing = self.db.get_payment_by_idempotency(req.idempotency_key)
        if existing:
            self.db.append_event(
                existing["pay_id"],
                "idempotent_replay",
                {"idempotency_key": req.idempotency_key, "status": existing["status"]},
            )
            return self._row_to_pay_response(existing, replayed=True)

        # Step 2: Hard rule — reject ANY payment request without a valid Guard-signed token
        if req.payment_token is None:
            raise HTTPException(
                status_code=403,
                detail="Payment rejected: missing Guard-signed PaymentToken (zero-bypass policy)",
            )

        tok = req.payment_token
        if tok.payment_rail not in ("tbc_sandbox_gel", "solana_x402_escrow"):
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported payment rail '{tok.payment_rail}'",
            )

        await self._verify_guard_payment_token(tok.model_dump())

        if tok.payment_rail == "solana_x402_escrow":
            return await self._execute_solana_x402_pay(req, tok)

        rec_id = req.rec_id or settings.default_rec_id
        card = self.db.get_card(rec_id)
        if not card:
            raise HTTPException(status_code=404, detail=f"Recurring card '{rec_id}' not found or inactive")

        order_id = req.order_id or f"ord_{uuid.uuid4().hex[:10]}"

        # Step 3: Execute payment (Live Flitt GEL / TBC TPay / local sandbox fallback)
        tbc_res = await self.tbc.execute_recurring_payment(
            rec_id=rec_id,
            amount_gel=tok.amount_gel,
            merchant_payment_id=order_id,
            extra=f"cart:{tok.cart_id[:16]}",
            simulate_bank_error=req.simulate_bank_error,
            async_mode=req.async_mode,
            checkout_mode=req.checkout_mode,
            flitt_rectoken=card.get("flitt_rectoken"),
        )
        pay_id = tbc_res["pay_id"]
        status = tbc_res["status"]
        checkout_url = tbc_res.get("checkout_url")

        recovery_hint = None
        if status == "Failed":
            code = tbc_res.get("bank_error_code") or "ERR"
            msg = tbc_res.get("bank_error_message") or "Gateway declined"
            recovery_hint = (
                f"Bank rejected ({code}): {msg}. "
                "Zero funds charged. Retry safely via /payment/recover/{pay_id} with a new idempotency_key."
            )

        mc_checkout: dict[str, Any] | None = None
        if status == "Succeeded" and req.sync_merchant_checkout:
            try:
                mc_checkout = await self.clients.sync_merchant_checkout(
                    cart_id=tok.cart_id,
                    cart_hash=tok.cart_hash,
                    payment_rail="tbc_sandbox_gel",
                    guard_token_id=tok.token_id,
                    idempotency_key=req.idempotency_key,
                )
            except Exception as exc:
                mc_checkout = {"sync_warning": str(exc)}

        self.db.save_payment(
            {
                "pay_id": pay_id,
                "idempotency_key": req.idempotency_key,
                "order_id": order_id,
                "cart_id": tok.cart_id,
                "mandate_id": tok.mandate_id,
                "guard_token_id": tok.token_id,
                "rec_id": rec_id,
                "payment_rail": "tbc_sandbox_gel",
                "amount_gel": tok.amount_gel,
                "amount_tetri": tok.amount_tetri,
                "amount_usdc": tok.amount_usdc,
                "status": status,
                "tbc_mode": tbc_res["tbc_mode"],
                "tbc_transaction_id": tbc_res.get("transaction_id"),
                "tbc_rrn": tbc_res.get("rrn"),
                "checkout_url": checkout_url,
                "bank_error_code": tbc_res.get("bank_error_code"),
                "recovery_hint": recovery_hint,
                "merchant_checkout": mc_checkout,
                "request": req.model_dump(exclude={"payment_token"}),
            }
        )
        self.db.append_event(
            pay_id,
            "guard_token_verified",
            {"token_id": tok.token_id, "amount_gel": tok.amount_gel},
        )
        self.db.append_event(
            pay_id,
            "tbc_execution_completed" if status == "Succeeded" else f"tbc_execution_{status.lower()}",
            {
                "rec_id": rec_id,
                "status": status,
                "tbc_mode": tbc_res["tbc_mode"],
                "transaction_id": tbc_res.get("transaction_id"),
                "rrn": tbc_res.get("rrn"),
                "checkout_url": checkout_url,
                "bank_error_code": tbc_res.get("bank_error_code"),
            },
        )

        # Hosted checkout URLs wait for user payment + polling/callback rather than auto-settling
        if status == "Processing" and not checkout_url:
            self._schedule_async_settlement(pay_id)

        saved = self.db.get_payment(pay_id)
        assert saved is not None
        return self._row_to_pay_response(saved, replayed=False)

    async def recover_failed_payment(
        self, failed_pay_id: str, req: RecoverPaymentRequest
    ) -> PayResponse:
        prev = self.db.get_payment(failed_pay_id)
        if not prev:
            raise HTTPException(status_code=404, detail=f"Payment '{failed_pay_id}' not found")
        if prev["status"] == "Succeeded":
            # Anti-double-charge invariant: never recharge an already succeeded payment!
            return self._row_to_pay_response(prev, replayed=True)
        if prev["status"] != "Failed":
            raise HTTPException(
                status_code=400,
                detail=f"Cannot recover payment in status '{prev['status']}'",
            )

        return await self.pay(
            PayRequest(
                payment_token=req.payment_token,
                idempotency_key=req.new_idempotency_key,
                rec_id=req.rec_id or prev["rec_id"],
                order_id=prev["order_id"],
                simulate_bank_error="none",
                async_mode=False,
            )
        )

    async def handle_tbc_callback(self, payload: TBCCallbackPayload) -> dict[str, Any]:
        row = self.db.get_payment(payload.PaymentId)
        if not row:
            raise HTTPException(status_code=404, detail=f"Payment '{payload.PaymentId}' not found")

        if payload.Signature:
            expected = compute_tbc_callback_hmac(
                settings.tbc_callback_secret,
                payload.PaymentId,
                payload.Status,
                payload.ResultCode,
            )
            if payload.Signature != expected:
                raise HTTPException(status_code=403, detail="Invalid TBC callback HMAC signature")

        # Never downgrade a Succeeded / Returned payment via late callback
        if row["status"] in ("Returned", "PartialReturned") or (
            row["status"] == "Succeeded" and payload.Status == "Succeeded"
        ):
            self.db.update_payment_status(payload.PaymentId, callback_received=True)
            return {"ok": True, "pay_id": payload.PaymentId, "status": row["status"], "note": "already_settled"}

        self.db.update_payment_status(
            payload.PaymentId,
            status=payload.Status,
            tbc_transaction_id=payload.TransactionId,
            tbc_rrn=payload.RRN,
            callback_received=True,
        )
        self.db.append_event(
            payload.PaymentId,
            "tbc_webhook_callback_received",
            {"status": payload.Status, "result_code": payload.ResultCode},
        )
        return {"ok": True, "pay_id": payload.PaymentId, "status": payload.Status}

    async def handle_flitt_callback(self, payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("signature"):
            if not verify_flitt_signature(settings.flitt_secret_key, payload):
                raise HTTPException(status_code=403, detail="Invalid Flitt callback SHA-1 signature")

        order_id = str(payload.get("order_id") or "")
        row = self.db.get_payment_by_order_id(order_id) if order_id else None
        if not row:
            raise HTTPException(status_code=404, detail=f"Payment for order_id '{order_id}' not found")

        mapped = map_flitt_status_to_internal(str(payload.get("order_status") or ""))
        if row["status"] in ("Returned", "PartialReturned") or (
            row["status"] == "Succeeded" and mapped == "Succeeded"
        ):
            self.db.update_payment_status(row["pay_id"], callback_received=True)
            return {"ok": True, "pay_id": row["pay_id"], "status": row["status"], "note": "already_settled"}

        rectoken = str(payload.get("rectoken") or "").strip()
        if rectoken and payload.get("masked_card"):
            self.db.upsert_card(
                row["rec_id"],
                str(payload["masked_card"]),
                "12/28",
                "FLITT SAVED CARD",
                flitt_rectoken=rectoken,
            )

        self.db.update_payment_status(
            row["pay_id"],
            status=mapped,
            tbc_transaction_id=str(payload.get("payment_id") or "") or None,
            tbc_rrn=str(payload.get("rrn") or "") or None,
            callback_received=True,
        )
        self.db.append_event(
            row["pay_id"],
            "flitt_webhook_callback_received",
            {"flitt_order_status": payload.get("order_status"), "mapped_status": mapped},
        )
        return {"ok": True, "pay_id": row["pay_id"], "status": mapped}

    async def poll_status(self, pay_id: str) -> PayResponse:
        row = self.db.get_payment(pay_id)
        if not row:
            raise HTTPException(status_code=404, detail=f"Payment '{pay_id}' not found")

        tbc_state = await self.tbc.get_payment_status(pay_id, order_id=row["order_id"])
        polled_status = str(tbc_state.get("status") or row["status"])

        if row["status"] == "Processing" and polled_status != "Processing":
            mc_checkout = None
            req_meta = json.loads(row.get("request_json") or "{}")
            if (
                polled_status == "Succeeded"
                and not row.get("merchant_checkout_json")
                and req_meta.get("sync_merchant_checkout")
            ):
                try:
                    mc_checkout = await self.clients.sync_merchant_checkout(
                        cart_id=row["cart_id"],
                        cart_hash="",
                        payment_rail="tbc_sandbox_gel",
                        guard_token_id=row["guard_token_id"],
                        idempotency_key=row["idempotency_key"],
                    )
                except Exception as exc:
                    mc_checkout = {"sync_warning": str(exc)}

            self.db.update_payment_status(
                pay_id,
                status=polled_status,
                tbc_transaction_id=tbc_state.get("transactionId"),
                tbc_rrn=tbc_state.get("rrn"),
                inc_poll=True,
                merchant_checkout=mc_checkout,
            )
            self.db.append_event(
                pay_id,
                "tbc_fallback_poll_settled",
                {"polled_status": polled_status, "flitt_order_status": tbc_state.get("flitt_order_status")},
            )
        else:
            self.db.update_payment_status(pay_id, inc_poll=True)
            self.db.append_event(
                pay_id,
                "tbc_status_polled",
                {"polled_status": polled_status, "flitt_order_status": tbc_state.get("flitt_order_status")},
            )

        updated = self.db.get_payment(pay_id)
        assert updated is not None
        return self._row_to_pay_response(updated, replayed=False)

    async def refund(self, req: RefundExecuteRequest) -> RefundExecuteResponse:
        existing = self.db.get_refund_by_idempotency(req.idempotency_key)
        if existing:
            orig = self.db.get_payment(existing["original_pay_id"])
            rem = (
                round(float(orig["amount_gel"]) - float(orig["returned_gel"]), 2)
                if orig
                else 0.0
            )
            return RefundExecuteResponse(
                refund_id=existing["refund_id"],
                original_pay_id=existing["original_pay_id"],
                order_id=existing["order_id"],
                guard_refund_token_id=existing["guard_refund_token_id"],
                idempotency_key=existing["idempotency_key"],
                idempotent_replay=True,
                status=existing["status"],
                refunded_gel=float(existing["amount_gel"]),
                refunded_usdc=(
                    float(existing["refunded_usdc"])
                    if existing.get("refunded_usdc") is not None
                    else None
                ),
                remaining_refundable_gel=max(0.0, rem),
                tbc_cancel_ref=existing["tbc_cancel_ref"],
                tbc_mode=existing["tbc_mode"],
                solana_tx_sig=existing.get("solana_tx_sig"),
                solana_explorer_url=existing.get("solana_explorer_url"),
                message=existing["message"],
            )

        if req.refund_token is None:
            raise HTTPException(
                status_code=403,
                detail="Refund rejected: missing Guard-signed RefundToken (zero-bypass policy)",
            )

        rtok = req.refund_token
        await self._verify_guard_refund_token(rtok.model_dump())

        orig = self.db.get_payment(req.original_pay_id)
        if not orig:
            raise HTTPException(
                status_code=404,
                detail=f"Original payment '{req.original_pay_id}' not found",
            )
        if orig["status"] not in ("Succeeded", "PartialReturned"):
            raise HTTPException(
                status_code=400,
                detail=f"Cannot refund payment in status '{orig['status']}'",
            )

        refund_amount = round(float(req.amount_gel or rtok.amount_gel), 2)
        if refund_amount > rtok.amount_gel + 0.01:
            raise HTTPException(
                status_code=403,
                detail=f"Requested refund {refund_amount} GEL exceeds Guard RefundToken limit {rtok.amount_gel} GEL",
            )

        already_returned = float(orig.get("returned_gel") or 0.0)
        remaining_before = round(float(orig["amount_gel"]) - already_returned, 2)
        if refund_amount > remaining_before + 0.01:
            raise HTTPException(
                status_code=400,
                detail=f"Refund {refund_amount} GEL exceeds remaining refundable balance {remaining_before} GEL",
            )

        refund_id = f"rfnd_{uuid.uuid4().hex[:12]}"
        orig_rail = orig.get("payment_rail") or "tbc_sandbox_gel"
        solana_tx_sig: str | None = None
        solana_explorer_url: str | None = None
        refunded_usdc: float | None = None

        if orig_rail == "solana_x402_escrow":
            if self.solana_refund_executor is None:
                raise HTTPException(
                    status_code=503,
                    detail="Solana escrow refund executor is not configured",
                )
            if abs(refund_amount - float(rtok.amount_gel)) <= 0.01:
                refunded_usdc = round(float(rtok.amount_usdc), 6)
            else:
                refunded_usdc = round(
                    float(rtok.amount_usdc) * (refund_amount / max(float(rtok.amount_gel), 0.01)),
                    6,
                )
            latest_audit = await self.clients.get_latest_audit_hash()
            sol_res = await self.solana_refund_executor(
                amount_usdc=refunded_usdc,
                order_id=orig["order_id"],
                refund_id=refund_id,
                latest_audit_hash=latest_audit,
            )
            solana_tx_sig = str(sol_res["tx_sig"])
            solana_explorer_url = sol_res.get("explorer_url")
            cancel_ref = solana_tx_sig
            mode_label = "solana_devnet_x402" if sol_res.get("on_chain") else "solana_sim_x402"
            msg = (
                f"Solana Escrow USDC refund executed via {mode_label} "
                f"({refunded_usdc:.4f} USDC / {refund_amount:.2f} GEL): {req.reason}"
            )
        else:
            tbc_cancel = await self.tbc.cancel_or_refund(
                orig["pay_id"],
                refund_amount,
                float(orig["amount_gel"]),
                order_id=orig["order_id"],
                reverse_id=req.idempotency_key,
                reason=req.reason,
            )
            cancel_ref = tbc_cancel["cancel_ref"]
            mode_label = tbc_cancel["tbc_mode"]
            msg = f"Refund executed via {mode_label} ({refund_amount:.2f} GEL): {req.reason}"

        new_returned_total = round(already_returned + refund_amount, 2)
        remaining_after = max(0.0, round(float(orig["amount_gel"]) - new_returned_total, 2))
        new_pay_status = "Returned" if remaining_after <= 0.01 else "PartialReturned"

        self.db.update_payment_status(
            orig["pay_id"],
            status=new_pay_status,
            returned_gel=new_returned_total,
        )
        self.db.save_refund(
            {
                "refund_id": refund_id,
                "idempotency_key": req.idempotency_key,
                "original_pay_id": orig["pay_id"],
                "order_id": rtok.order_id,
                "guard_refund_token_id": rtok.token_id,
                "amount_gel": refund_amount,
                "refunded_usdc": refunded_usdc,
                "status": new_pay_status,
                "tbc_cancel_ref": cancel_ref,
                "tbc_mode": mode_label,
                "solana_tx_sig": solana_tx_sig,
                "solana_explorer_url": solana_explorer_url,
                "message": msg,
            }
        )
        self.db.append_event(
            orig["pay_id"],
            "solana_refund_executed" if orig_rail == "solana_x402_escrow" else "tbc_refund_executed",
            {
                "refund_id": refund_id,
                "amount_gel": refund_amount,
                "refunded_usdc": refunded_usdc,
                "guard_refund_token_id": rtok.token_id,
                "cancel_ref": cancel_ref,
                "solana_explorer_url": solana_explorer_url,
                "mode": mode_label,
            },
        )

        return RefundExecuteResponse(
            refund_id=refund_id,
            original_pay_id=orig["pay_id"],
            order_id=rtok.order_id,
            guard_refund_token_id=rtok.token_id,
            idempotency_key=req.idempotency_key,
            idempotent_replay=False,
            status=new_pay_status,
            refunded_gel=refund_amount,
            refunded_usdc=refunded_usdc,
            remaining_refundable_gel=remaining_after,
            tbc_cancel_ref=cancel_ref,
            tbc_mode=mode_label,
            solana_tx_sig=solana_tx_sig,
            solana_explorer_url=solana_explorer_url,
            message=msg,
        )
