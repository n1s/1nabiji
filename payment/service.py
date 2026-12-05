from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any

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


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


class PaymentService:
    """Stage 4 + Stage 9: Payment Service (TBC/Flitt GEL + Solana Delegate View).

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
    ) -> None:
        self.db = db or PaymentDatabase(settings.db_path, settings.default_rec_id)
        self.tbc = tbc or TBCSandboxClient()
        self.clients = clients or GuardAndMerchantClient()
        self.solana_delegate = solana_delegate or PaymentDelegateView()
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def _row_to_pay_response(self, row: dict[str, Any], *, replayed: bool = False) -> PayResponse:
        mc = json.loads(row["merchant_checkout_json"]) if row.get("merchant_checkout_json") else None
        return PayResponse(
            pay_id=row["pay_id"],
            order_id=row["order_id"],
            cart_id=row["cart_id"],
            mandate_id=row["mandate_id"],
            guard_token_id=row["guard_token_id"],
            idempotency_key=row["idempotency_key"],
            idempotent_replay=replayed,
            status=row["status"],
            amount_gel=float(row["amount_gel"]),
            amount_tetri=int(row["amount_tetri"]),
            rec_id=row["rec_id"],
            tbc_mode=row["tbc_mode"],
            tbc_transaction_id=row.get("tbc_transaction_id"),
            tbc_rrn=row.get("tbc_rrn"),
            checkout_url=row.get("checkout_url"),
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
        if tok.payment_rail != "tbc_sandbox_gel":
            raise HTTPException(
                status_code=400,
                detail=f"Payment rail mismatch: expected 'tbc_sandbox_gel', got '{tok.payment_rail}'",
            )

        await self._verify_guard_payment_token(tok.model_dump())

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
                "amount_gel": tok.amount_gel,
                "amount_tetri": tok.amount_tetri,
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
                remaining_refundable_gel=max(0.0, rem),
                tbc_cancel_ref=existing["tbc_cancel_ref"],
                tbc_mode=existing["tbc_mode"],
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

        tbc_cancel = await self.tbc.cancel_or_refund(
            orig["pay_id"],
            refund_amount,
            float(orig["amount_gel"]),
            order_id=orig["order_id"],
            reverse_id=req.idempotency_key,
            reason=req.reason,
        )
        new_returned_total = round(already_returned + refund_amount, 2)
        remaining_after = max(0.0, round(float(orig["amount_gel"]) - new_returned_total, 2))
        new_pay_status = "Returned" if remaining_after <= 0.01 else "PartialReturned"

        refund_id = f"rfnd_{uuid.uuid4().hex[:12]}"
        msg = f"Refund executed via {tbc_cancel['tbc_mode']} ({refund_amount:.2f} GEL): {req.reason}"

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
                "status": new_pay_status,
                "tbc_cancel_ref": tbc_cancel["cancel_ref"],
                "tbc_mode": tbc_cancel["tbc_mode"],
                "message": msg,
            }
        )
        self.db.append_event(
            orig["pay_id"],
            "tbc_refund_executed",
            {
                "refund_id": refund_id,
                "amount_gel": refund_amount,
                "guard_refund_token_id": rtok.token_id,
                "cancel_ref": tbc_cancel["cancel_ref"],
                "mode": tbc_cancel["tbc_mode"],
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
            remaining_refundable_gel=remaining_after,
            tbc_cancel_ref=tbc_cancel["cancel_ref"],
            tbc_mode=tbc_cancel["tbc_mode"],
            message=msg,
        )
