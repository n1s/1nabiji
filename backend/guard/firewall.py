from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from guard.audit_log import GuardDatabase
from guard.config import settings
from guard.crypto import (
    load_or_create_ed25519_keypair,
    public_key_to_b64,
    sign_payload_ed25519,
    verify_payload_ed25519,
)
from guard.fx_feed import NBGFeedService
from guard.llm_guard import GuardLLMInspector
from guard.merchant_client import MerchantVerificationClient
from guard import proof as approval_proof
from guard.models import (
    UpdateMandateRequest,
    AP2Mandate,
    CreateMandateRequest,
    GuardLLMInspectRequest,
    HITLDecisionRequest,
    PaymentAuthorizeRequest,
    PaymentAuthorizeResponse,
    PaymentToken,
    RefundAuthorizeRequest,
    RefundAuthorizeResponse,
    RefundToken,
    VerifyPaymentTokenRequest,
    VerifyRefundTokenRequest,
    VoiceIntentProof,
    VoiceIntentSignRequest,
)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _norm_addr(addr: str) -> str:
    return re.sub(r"\s+", " ", (addr or "").strip().lower())


def _compute_photo_sha256(req: RefundAuthorizeRequest) -> str:
    if req.photo_sha256:
        return req.photo_sha256.strip().lower()
    if req.photo_base64:
        try:
            raw = base64.b64decode(req.photo_base64)
        except Exception:
            raw = req.photo_base64.encode("utf-8")
        return hashlib.sha256(raw).hexdigest()
    return hashlib.sha256(f"no-photo:{req.order_id}".encode("utf-8")).hexdigest()


class GuardFirewall:
    """Independent deterministic Guard firewall + Ed25519 AP2/Tokens + OpenAI Guard LLM."""

    def __init__(
        self,
        *,
        db: GuardDatabase | None = None,
        fx: NBGFeedService | None = None,
        llm: GuardLLMInspector | None = None,
        merchant: MerchantVerificationClient | None = None,
        keys_dir: Path | None = None,
        solana_allowance_checker: Any | None = None,
    ) -> None:
        self.db = db or GuardDatabase(settings.db_path)
        self.fx = fx or NBGFeedService(self.db)
        self.llm = llm or GuardLLMInspector()
        self.merchant = merchant or MerchantVerificationClient()
        self.solana_allowance_checker = solana_allowance_checker

        kdir = keys_dir or settings.keys_dir
        self.principal_priv, self.principal_pub = load_or_create_ed25519_keypair(
            kdir / "principal_ed25519.json"
        )
        self.guard_priv, self.guard_pub = load_or_create_ed25519_keypair(
            kdir / "guard_ed25519.json"
        )
        self.voice_priv, self.voice_pub = load_or_create_ed25519_keypair(
            kdir / "voice_gateway_ed25519.json"
        )

    def public_keys(self) -> dict[str, str]:
        return {
            "algorithm": "Ed25519",
            "principal_public_key": public_key_to_b64(self.principal_pub),
            "guard_public_key": public_key_to_b64(self.guard_pub),
            "voice_public_key": public_key_to_b64(self.voice_pub),
        }

    # ------------------------------------------------------------------
    # 1. AP2 Mandate (Ed25519)
    # ------------------------------------------------------------------
    def _family_mandate(
        self, principal: str, beneficiary: str, payment_rail: str, now: datetime
    ) -> AP2Mandate | None:
        """The live mandate this pair already has, if any.

        Limits are the family's decision, not a per-call default: returning the
        existing mandate is what makes "the ceiling she set" mean something for
        the next conversation, the next phone and the next day.
        """
        for raw in self.db.list_mandates(limit=200):
            try:
                candidate = AP2Mandate(**raw)
            except Exception:  # noqa: BLE001 - a malformed row must not block the rest
                continue
            if (
                candidate.principal != principal
                or candidate.beneficiary != beneficiary
                or candidate.payment_rail != payment_rail
            ):
                continue
            try:
                expires = datetime.fromisoformat(candidate.expires)
            except ValueError:
                continue
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            if expires > now:
                return candidate
        return None

    def create_mandate(self, req: CreateMandateRequest) -> AP2Mandate:
        now = _now_utc()
        if not req.replace:
            existing = self._family_mandate(
                req.principal, req.beneficiary, req.payment_rail, now
            )
            if existing is not None:
                return existing
        exp = now + timedelta(hours=req.ttl_hours)
        mandate_id = f"ap2_{uuid.uuid4().hex[:12]}"
        defaults = AP2Mandate(
            mandate_id=mandate_id,
            created_at=now.isoformat(),
            expires=exp.isoformat(),
            principal_public_key=public_key_to_b64(self.principal_pub),
            signature="",
        )
        unsigned = {
            "mandate_id": mandate_id,
            "principal": req.principal,
            "beneficiary": req.beneficiary,
            "payment_rail": req.payment_rail,
            "merchants_allowed": (
                req.merchants_allowed
                if req.merchants_allowed is not None
                else defaults.merchants_allowed
            ),
            "categories_allowed": (
                req.categories_allowed
                if req.categories_allowed is not None
                else defaults.categories_allowed
            ),
            "categories_blocked": (
                req.categories_blocked
                if req.categories_blocked is not None
                else defaults.categories_blocked
            ),
            "daily_limit_gel": req.daily_limit_gel,
            "per_order_auto_limit_gel": req.per_order_auto_limit_gel,
            "auto_refund_limit_gel": req.auto_refund_limit_gel,
            "max_orders_per_day": req.max_orders_per_day,
            "require_voice_readback_confirm": req.require_voice_readback_confirm,
            "fx_quote_ttl_sec": req.fx_quote_ttl_sec,
            "delivery_address": req.delivery_address,
            "created_at": now.isoformat(),
            "expires": exp.isoformat(),
            "principal_public_key": public_key_to_b64(self.principal_pub),
        }
        sig = sign_payload_ed25519(self.principal_priv, unsigned)
        mandate = AP2Mandate(**unsigned, signature=sig)
        self.db.save_mandate(mandate_id, mandate.model_dump())
        self.db.append_audit(
            actor=req.principal,
            action="mandate_created",
            decision="SIGNED",
            details={
                "mandate_id": mandate_id,
                "daily_limit_gel": mandate.daily_limit_gel,
                "per_order_auto_limit_gel": mandate.per_order_auto_limit_gel,
                "auto_refund_limit_gel": mandate.auto_refund_limit_gel,
                "payment_rail": mandate.payment_rail,
            },
        )
        return mandate

    def enrol_approver(self, req: "CreateApproverRequest") -> dict[str, Any]:
        """Remember a phone's public key. The private half never arrives."""
        approval_proof.verify_device_signature  # imported with the module
        created = _now_utc().isoformat()
        self.db.save_approver(req.approver_id, req.public_key_b64, req.label, created)
        self.db.append_audit(
            actor="family",
            action="approver_enrolled",
            decision="SIGNED",
            details={"approver_id": req.approver_id, "label": req.label},
        )
        return {
            "approver_id": req.approver_id,
            "public_key_b64": req.public_key_b64,
            "label": req.label,
            "created_at": created,
        }

    def list_approvers(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.db.list_approvers(limit=limit)

    def remove_approver(self, approver_id: str) -> bool:
        removed = self.db.delete_approver(approver_id)
        if removed:
            self.db.append_audit(
                actor="family",
                action="approver_removed",
                decision="REVOKED",
                details={"approver_id": approver_id},
            )
        return removed

    def _verify_approval(
        self, req: HITLDecisionRequest, hitl_id: str, amount_gel: float
    ) -> tuple[bool, str | None]:
        """Whether a real verification backs this approval, and why not if not.

        Two ways, both checkable here: a proof this server signed after it
        verified an assertion (Telegram), or a signature from a phone the family
        enrolled. Nothing else counts — in particular, not the caller's word.
        """
        ok, why = approval_proof.verify(
            req.approval_proof, hitl_id=hitl_id, amount_gel=amount_gel
        )
        if ok:
            return True, None
        assertion = req.device_assertion
        if assertion is None:
            return False, why or "approval_proof_missing"
        approver = self.db.get_approver(assertion.approver_id)
        if not approver:
            return False, "approver_not_enrolled"
        now = int(time.time())
        if abs(now - int(assertion.issued_at)) > approval_proof.TTL_SEC:
            return False, "approver_assertion_expired"
        message = approval_proof.approval_message(hitl_id, amount_gel, assertion.issued_at)
        return approval_proof.verify_device_signature(
            approver["public_key_b64"], assertion.signature_b64, message
        )

    def list_mandates(self, limit: int = 50) -> list[AP2Mandate]:
        return [AP2Mandate(**p) for p in self.db.list_mandates(limit=limit)]

    def update_mandate(self, mandate_id: str, req: "UpdateMandateRequest") -> AP2Mandate:
        """Patch an existing mandate in place, re-signing it.

        Editing (not re-creating) matters: every POST /guard/mandates produces a
        new mandate id and a new audit event, so a limits screen that always
        created would leave the family with dozens of orphaned mandates and an
        audit trail that cannot answer "what is the limit now".
        """
        existing = self.get_mandate(mandate_id)
        if not existing:
            raise KeyError(f"Mandate '{mandate_id}' not found")

        payload = existing.model_dump()
        changes: dict[str, Any] = {}
        for field, value in req.model_dump(exclude_none=True).items():
            if field == "ttl_hours":
                continue
            if payload.get(field) != value:
                changes[field] = value
                payload[field] = value

        if "ttl_hours" in req.model_dump(exclude_none=True):
            payload["expires"] = (
                datetime.fromisoformat(payload["created_at"])
                + timedelta(hours=int(req.ttl_hours))
            ).isoformat()
            changes["expires"] = payload["expires"]

        if not changes:
            return existing

        # Re-sign: the signature covers the payload, so an edited mandate with
        # the old signature would fail verification and block every payment.
        unsigned = {k: v for k, v in payload.items() if k != "signature"}
        payload["signature"] = sign_payload_ed25519(self.principal_priv, unsigned)
        mandate = AP2Mandate(**payload)
        self.db.save_mandate(mandate_id, mandate.model_dump())
        self.db.append_audit(
            actor=mandate.principal,
            action="mandate_updated",
            decision="SIGNED",
            details={"mandate_id": mandate_id, "changes": changes},
        )
        return mandate

    def get_mandate(self, mandate_id: str) -> AP2Mandate | None:
        raw = self.db.get_mandate(mandate_id)
        return AP2Mandate(**raw) if raw else None

    def verify_mandate(self, mandate: AP2Mandate) -> tuple[bool, str | None]:
        sig_ok = verify_payload_ed25519(
            mandate.principal_public_key, mandate.model_dump(), mandate.signature
        )
        if not sig_ok:
            return False, "invalid_mandate_ed25519_signature"
        if datetime.fromisoformat(mandate.expires) < _now_utc():
            return False, "mandate_expired"
        return True, None

    # ------------------------------------------------------------------
    # 2. Voice Intent Proof (Ed25519)
    # ------------------------------------------------------------------
    def sign_voice_intent(self, req: VoiceIntentSignRequest) -> VoiceIntentProof:
        ts = _now_utc().isoformat()
        pub_b64 = public_key_to_b64(self.voice_pub)
        unsigned = {
            "cart_id": req.cart_id,
            "cart_hash": req.cart_hash,
            "confirmed_text": req.confirmed_text,
            "method": req.method,
            "timestamp": ts,
            "voice_public_key": pub_b64,
        }
        sig = sign_payload_ed25519(self.voice_priv, unsigned)
        return VoiceIntentProof(**unsigned, signature=sig)

    def verify_voice_intent(
        self, intent: VoiceIntentProof | None, cart_id: str, cart_hash: str
    ) -> tuple[bool, str | None]:
        if intent is None:
            return False, "missing_voice_confirmed_intent"
        if intent.cart_id != cart_id or intent.cart_hash != cart_hash:
            return False, "voice_intent_cart_mismatch"
        if not verify_payload_ed25519(
            intent.voice_public_key, intent.model_dump(), intent.signature
        ):
            return False, "invalid_voice_intent_ed25519_signature"
        return True, None

    # ------------------------------------------------------------------
    # 3. Payment Token Issuance & Verification
    # ------------------------------------------------------------------
    def _issue_payment_token(
        self,
        *,
        mandate: AP2Mandate,
        cart_mandate: dict[str, Any],
        amount_gel: float,
        amount_tetri: int,
        fx_quote_id: str,
        gel_per_usd: float,
    ) -> PaymentToken:
        now = _now_utc()
        exp = now + timedelta(seconds=settings.payment_token_ttl_sec)
        token_id = f"ptok_{uuid.uuid4().hex[:12]}"
        amount_usdc = round(amount_gel / max(gel_per_usd, 0.01), 4)
        pub_b64 = public_key_to_b64(self.guard_pub)

        unsigned = {
            "token_type": "guard_payment_token",
            "token_id": token_id,
            "mandate_id": mandate.mandate_id,
            "cart_id": cart_mandate["cart_id"],
            "cart_hash": cart_mandate["cart_hash"],
            "merchant_id": cart_mandate["merchant_id"],
            "venue_slug": cart_mandate["venue_slug"],
            "payment_rail": mandate.payment_rail,
            "amount_gel": amount_gel,
            "amount_tetri": amount_tetri,
            "amount_usdc": amount_usdc,
            "fx_quote_id": fx_quote_id,
            "gel_per_usd": gel_per_usd,
            "delivery_address": cart_mandate["delivery_address"],
            "issued_at": now.isoformat(),
            "expires_at": exp.isoformat(),
            "guard_public_key": pub_b64,
        }
        sig = sign_payload_ed25519(self.guard_priv, unsigned)
        tok = PaymentToken(**unsigned, signature=sig)
        self.db.save_token(token_id, "guard_payment_token", tok.model_dump())
        return tok

    def verify_payment_token(
        self, req: VerifyPaymentTokenRequest
    ) -> tuple[bool, str]:
        tok = req.payment_token
        if not verify_payload_ed25519(
            tok.guard_public_key, tok.model_dump(), tok.signature
        ):
            return False, "invalid_guard_token_signature"
        if tok.guard_public_key != public_key_to_b64(self.guard_pub):
            return False, "untrusted_guard_public_key"
        if datetime.fromisoformat(tok.expires_at) < _now_utc():
            return False, "payment_token_expired"
        ok, msg = self.db.check_and_consume_token(
            tok.token_id, "guard_payment_token", consume=req.consume
        )
        if not ok:
            return False, msg
        if req.consume:
            self.db.append_audit(
                actor="payment_service",
                action="payment_token_consumed",
                decision="CONSUMED",
                details={"token_id": tok.token_id, "cart_id": tok.cart_id, "amount_gel": tok.amount_gel},
            )
        return True, "ok"

    # ------------------------------------------------------------------
    # 4. Main Payment Authorization (Independent Checks + Guard LLM)
    # ------------------------------------------------------------------
    async def authorize_payment(
        self, req: PaymentAuthorizeRequest
    ) -> PaymentAuthorizeResponse:
        blocked_rules: list[str] = []

        # Rule 1: Load & verify AP2 Mandate Ed25519 signature + expiry
        mandate = self.get_mandate(req.mandate_id)
        if not mandate:
            aud = self.db.append_audit(
                actor="guard",
                action="authorize_payment",
                decision="BLOCKED",
                details={"mandate_id": req.mandate_id, "cart_id": req.cart_id, "reason": "mandate_not_found"},
            )
            llm_clean = await self.llm.inspect(
                GuardLLMInspectRequest(transcript=req.transcript, buyer_note=req.buyer_note)
            )
            return PaymentAuthorizeResponse(
                decision="BLOCKED",
                reason=f"AP2 mandate '{req.mandate_id}' not found",
                blocked_rules=["mandate_not_found"],
                llm_verdict=llm_clean,
                audit_hash=aud["entry_hash"],
            )

        m_ok, m_err = self.verify_mandate(mandate)
        if not m_ok and m_err:
            blocked_rules.append(m_err)

        # Rule 2: Independently fetch canonical Cart Mandate & verified prices from Merchant
        try:
            cart_resp = await self.merchant.get_cart(req.cart_id)
            cart_mandate = cart_resp["cart_mandate"]
            verify_resp = await self.merchant.verify_cart_prices(req.cart_id)
        except Exception as exc:
            aud = self.db.append_audit(
                actor="guard",
                action="authorize_payment",
                decision="BLOCKED",
                details={"mandate_id": mandate.mandate_id, "cart_id": req.cart_id, "reason": f"merchant_lookup_failed:{exc}"},
            )
            llm_clean = await self.llm.inspect(
                GuardLLMInspectRequest(transcript=req.transcript, buyer_note=req.buyer_note)
            )
            return PaymentAuthorizeResponse(
                decision="BLOCKED",
                reason=f"Merchant canonical verification failed: {exc}",
                blocked_rules=blocked_rules + ["merchant_verification_failed"],
                llm_verdict=llm_clean,
                audit_hash=aud["entry_hash"],
            )

        canonical_total_gel = float(verify_resp["canonical_total_gel"])
        canonical_total_tetri = int(verify_resp["canonical_total_tetri"])
        canonical_items: list[dict[str, Any]] = verify_resp.get("items") or cart_mandate.get("items", [])

        if not verify_resp.get("valid", False):
            blocked_rules.append(f"canonical_price_invalid:{verify_resp.get('mismatch_reason')}")

        if req.claimed_total_gel is not None and abs(req.claimed_total_gel - canonical_total_gel) > 0.01:
            blocked_rules.append(
                f"price_tampering:claimed={req.claimed_total_gel},canonical={canonical_total_gel}"
            )

        # Rule 3: Merchant allowlist
        merchant_id = str(cart_mandate["merchant_id"])
        if mandate.merchants_allowed and merchant_id not in mandate.merchants_allowed:
            blocked_rules.append(f"merchant_not_allowed:{merchant_id}")

        # Rule 4: Categories allowlist & blocklist (alcohol/tobacco/gift_card)
        for it in canonical_items:
            cat = str(it.get("category") or "grocery").lower()
            if cat in {c.lower() for c in mandate.categories_blocked}:
                blocked_rules.append(f"blocked_category:{cat}")
            elif mandate.categories_allowed and cat not in {c.lower() for c in mandate.categories_allowed}:
                blocked_rules.append(f"category_not_allowed:{cat}")

        # Rule 5: Delivery address match
        if _norm_addr(cart_mandate.get("delivery_address", "")) != _norm_addr(mandate.delivery_address):
            blocked_rules.append("delivery_address_mismatch")

        # Rule 6: NBG FX Quote (TTL <= mandate.fx_quote_ttl_sec + anti-tamper)
        fx_ok, fx_quote, fx_err = await self.fx.validate_or_get(
            quote_id=req.fx_quote_id,
            claimed_gel_per_usd=req.claimed_gel_per_usd,
            max_ttl_sec=mandate.fx_quote_ttl_sec,
        )
        if not fx_ok and fx_err:
            blocked_rules.append(fx_err)

        # Rule 7: Voice Gateway Ed25519 user_confirmed_intent
        if mandate.require_voice_readback_confirm:
            v_ok, v_err = self.verify_voice_intent(
                req.voice_intent, cart_mandate["cart_id"], cart_mandate["cart_hash"]
            )
            if not v_ok and v_err:
                blocked_rules.append(v_err)

        # Rule 8: Daily limit & max orders per day
        orders_before, spent_before = self.db.get_daily_usage(mandate.mandate_id)
        if orders_before >= mandate.max_orders_per_day:
            blocked_rules.append(
                f"max_orders_per_day_exceeded:{orders_before}/{mandate.max_orders_per_day}"
            )
        if round(spent_before + canonical_total_gel, 2) > mandate.daily_limit_gel:
            blocked_rules.append(
                f"daily_limit_exceeded:{spent_before + canonical_total_gel:.2f}>{mandate.daily_limit_gel:.2f}"
            )

        # Rule 9: Guard LLM + Deterministic Prompt-Injection Inspection (OpenAI SDK)
        llm_verdict = await self.llm.inspect(
            GuardLLMInspectRequest(
                items=canonical_items,
                transcript=req.transcript,
                buyer_note=req.buyer_note,
            )
        )
        if not llm_verdict.safe:
            blocked_rules.append(
                f"guard_llm_security_block:{','.join(llm_verdict.attack_types or ['suspicious'])}"
            )

        # Rule 9b: Solana SPL Delegate allowance & Emergency Freeze check (when rail is solana_x402_escrow)
        if (
            mandate.payment_rail == "solana_x402_escrow"
            and self.solana_allowance_checker is not None
            and fx_quote is not None
        ):
            required_usdc = round(canonical_total_gel / max(fx_quote.gel_per_usd, 0.01), 4)
            sol_res = await self.solana_allowance_checker(required_usdc)
            if not sol_res.get("allowed", False):
                if sol_res.get("frozen"):
                    blocked_rules.append("solana_emergency_freeze_revoked")
                else:
                    blocked_rules.append(
                        f"solana_delegate_allowance_insufficient:{sol_res.get('reason', 'blocked')}"
                    )

        # Decision: BLOCKED if any hard or security rule triggered
        if blocked_rules:
            reason = f"Blocked by Guard: {', '.join(blocked_rules)}"
            aud = self.db.append_audit(
                actor="guard",
                action="authorize_payment",
                decision="BLOCKED",
                details={
                    "mandate_id": mandate.mandate_id,
                    "cart_id": req.cart_id,
                    "merchant_id": merchant_id,
                    "canonical_total_gel": canonical_total_gel,
                    "blocked_rules": blocked_rules,
                    "llm_safe": llm_verdict.safe,
                    "llm_used": llm_verdict.used_llm,
                },
            )
            return PaymentAuthorizeResponse(
                decision="BLOCKED",
                reason=reason,
                blocked_rules=blocked_rules,
                llm_verdict=llm_verdict,
                fx_quote=fx_quote,
                canonical_total_gel=canonical_total_gel,
                daily_spent_before_gel=spent_before,
                daily_orders_before=orders_before,
                audit_hash=aud["entry_hash"],
            )

        assert fx_quote is not None

        # Rule 10: Human-in-the-Loop (HITL) when total > per_order_auto_limit_gel (40 GEL)
        if canonical_total_gel > mandate.per_order_auto_limit_gel:
            # One cart, one request: a double tap on "yes" — or an agent that
            # retries — used to raise a fresh HITL per attempt, so the family saw
            # three identical cards and could approve the same purchase twice.
            existing = self._pending_hitl_for(mandate.mandate_id, req.cart_id)
            if existing is not None:
                aud = self.db.append_audit(
                    actor="guard",
                    action="authorize_payment",
                    decision="HITL_REQUIRED",
                    details={
                        "mandate_id": mandate.mandate_id,
                        "cart_id": req.cart_id,
                        "hitl_request_id": existing,
                        "reused": True,
                    },
                )
                return PaymentAuthorizeResponse(
                    decision="HITL_REQUIRED",
                    reason=(
                        f"Order total {canonical_total_gel:.2f} GEL exceeds auto-limit "
                        f"{mandate.per_order_auto_limit_gel:.2f} GEL — family approval required"
                    ),
                    blocked_rules=[],
                    llm_verdict=llm_verdict,
                    fx_quote=fx_quote,
                    canonical_total_gel=canonical_total_gel,
                    daily_spent_before_gel=spent_before,
                    daily_orders_before=orders_before,
                    hitl_request_id=existing,
                    audit_hash=aud["entry_hash"],
                )
            hitl_id = f"hitl_{uuid.uuid4().hex[:12]}"
            self.db.save_hitl_request(
                hitl_id=hitl_id,
                mandate_id=mandate.mandate_id,
                cart_id=req.cart_id,
                request_json=json.dumps(
                    {
                        "cart_mandate": cart_mandate,
                        "fx_quote": fx_quote.model_dump(),
                    },
                    ensure_ascii=False,
                ),
                canonical_total_gel=canonical_total_gel,
                fx_quote_id=fx_quote.quote_id,
            )
            aud = self.db.append_audit(
                actor="guard",
                action="authorize_payment",
                decision="HITL_REQUIRED",
                details={
                    "mandate_id": mandate.mandate_id,
                    "cart_id": req.cart_id,
                    "hitl_request_id": hitl_id,
                    "canonical_total_gel": canonical_total_gel,
                    "per_order_auto_limit_gel": mandate.per_order_auto_limit_gel,
                },
            )
            return PaymentAuthorizeResponse(
                decision="HITL_REQUIRED",
                reason=(
                    f"Order total {canonical_total_gel:.2f} GEL exceeds auto-limit "
                    f"{mandate.per_order_auto_limit_gel:.2f} GEL — family approval required"
                ),
                blocked_rules=[],
                llm_verdict=llm_verdict,
                fx_quote=fx_quote,
                canonical_total_gel=canonical_total_gel,
                daily_spent_before_gel=spent_before,
                daily_orders_before=orders_before,
                hitl_request_id=hitl_id,
                audit_hash=aud["entry_hash"],
            )

        # APPROVED: record daily usage & issue one-time Ed25519 PaymentToken
        token = self._issue_payment_token(
            mandate=mandate,
            cart_mandate=cart_mandate,
            amount_gel=canonical_total_gel,
            amount_tetri=canonical_total_tetri,
            fx_quote_id=fx_quote.quote_id,
            gel_per_usd=fx_quote.gel_per_usd,
        )
        new_cnt, new_spent = self.db.record_daily_usage(
            mandate.mandate_id, canonical_total_gel
        )
        aud = self.db.append_audit(
            actor="guard",
            action="authorize_payment",
            decision="APPROVED",
            details={
                "mandate_id": mandate.mandate_id,
                "cart_id": req.cart_id,
                "merchant_id": merchant_id,
                "token_id": token.token_id,
                "amount_gel": canonical_total_gel,
                "amount_usdc": token.amount_usdc,
                "fx_quote_id": fx_quote.quote_id,
                "daily_orders_after": new_cnt,
                "daily_spent_after_gel": new_spent,
            },
        )
        return PaymentAuthorizeResponse(
            decision="APPROVED",
            reason="All deterministic AP2 rules & Guard LLM security checks passed",
            blocked_rules=[],
            llm_verdict=llm_verdict,
            fx_quote=fx_quote,
            canonical_total_gel=canonical_total_gel,
            daily_spent_before_gel=spent_before,
            daily_orders_before=orders_before,
            payment_token=token,
            audit_hash=aud["entry_hash"],
        )

    # ------------------------------------------------------------------
    # 5. Family Cabinet HITL Approval (> 40 GEL)
    # ------------------------------------------------------------------
    def _pending_hitl_for(self, mandate_id: str, cart_id: str) -> str | None:
        """The request this cart is already waiting on, if any."""
        for row in self.db.list_hitl_requests(status="PENDING", limit=200):
            if str(row.get("cart_id")) == cart_id and str(row.get("mandate_id")) == mandate_id:
                return str(row.get("hitl_id"))
        return None

    def _cart_already_paid(self, cart_id: str) -> str | None:
        """The request that approved this cart, if one already did.

        Two approvals of one cart is two payments: the token was issued and spent
        the first time, and a duplicate request left pending behind it is exactly
        how a cart gets paid twice.
        """
        for row in self.db.list_hitl_requests(status="APPROVED", limit=200):
            if str(row.get("cart_id")) == cart_id:
                return str(row.get("hitl_id"))
        return None

    async def decide_hitl(
        self, hitl_id: str, req: HITLDecisionRequest
    ) -> PaymentAuthorizeResponse:
        row = self.db.get_hitl_request(hitl_id)
        if not row:
            raise KeyError(f"HITL request '{hitl_id}' not found")
        already = self._cart_already_paid(str(row.get("cart_id")))
        if already is not None and req.approve:
            self.db.update_hitl_decision(hitl_id, "BLOCKED_DUPLICATE", req.decided_by, "Cart already paid", None)
            aud = self.db.append_audit(
                actor=req.decided_by,
                action="hitl_decision",
                decision="BLOCKED",
                details={"hitl_id": hitl_id, "cart_id": row.get("cart_id"), "reason": f"cart_already_paid:{already}"},
            )
            llm_verdict = await self.llm.inspect(GuardLLMInspectRequest(items=[]))
            return PaymentAuthorizeResponse(
                decision="BLOCKED",
                reason="This cart has already been paid once — a second approval would charge twice.",
                blocked_rules=[f"cart_already_paid:{already}"],
                llm_verdict=llm_verdict,
                hitl_request_id=hitl_id,
                audit_hash=aud["entry_hash"],
            )
        if row["status"] != "PENDING":
            raise ValueError(f"HITL request '{hitl_id}' already decided: {row['status']}")

        mandate = self.get_mandate(row["mandate_id"])
        if not mandate:
            raise KeyError(f"Mandate '{row['mandate_id']}' not found")

        saved = json.loads(row["request_json"])
        cart_mandate = saved["cart_mandate"]
        canonical_total_gel = float(row["canonical_total_gel"])
        fx_quote = await self.fx.get_quote(ttl_sec=mandate.fx_quote_ttl_sec)
        llm_verdict = await self.llm.inspect(GuardLLMInspectRequest(items=[]))

        if not req.approve:
            self.db.update_hitl_decision(
                hitl_id, "DECLINED", req.decided_by, req.note, None
            )
            aud = self.db.append_audit(
                actor=req.decided_by,
                action="hitl_decision",
                decision="BLOCKED",
                details={"hitl_id": hitl_id, "cart_id": row["cart_id"], "note": req.note},
            )
            return PaymentAuthorizeResponse(
                decision="BLOCKED",
                reason=f"Declined by family principal ({req.decided_by})",
                blocked_rules=["hitl_declined"],
                llm_verdict=llm_verdict,
                fx_quote=fx_quote,
                canonical_total_gel=canonical_total_gel,
                hitl_request_id=hitl_id,
                audit_hash=aud["entry_hash"],
            )

        # --- Biometric gate (security boundary, not a UI concern) -----------
        # Anything above the mandate's auto-approve limit must carry a proof the
        # guard can check for itself: a short-lived, HMAC-signed statement bound
        # to this request and amount, issued by whoever verified the assertion.
        # Trusting a `biometric_verified` flag here meant any caller holding the
        # family password could approve its own big purchase, which made the
        # whole "fingerprint for big purchases" story decorative.
        bio_ok, bio_why = (True, None)
        if canonical_total_gel > mandate.per_order_auto_limit_gel:
            bio_ok, bio_why = self._verify_approval(req, hitl_id, canonical_total_gel)
        if not bio_ok:
            self.db.update_hitl_decision(
                hitl_id, "BLOCKED_BIOMETRIC", req.decided_by, f"Biometric required: {bio_why}", None
            )
            aud = self.db.append_audit(
                actor=req.decided_by,
                action="hitl_decision",
                decision="BLOCKED",
                details={
                    "hitl_id": hitl_id,
                    "reason": f"biometric_required_above_auto_limit:{bio_why}",
                    "canonical_total_gel": canonical_total_gel,
                    "auto_limit_gel": mandate.per_order_auto_limit_gel,
                },
            )
            return PaymentAuthorizeResponse(
                decision="BLOCKED",
                reason=(
                    f"Biometric confirmation required for orders above "
                    f"{mandate.per_order_auto_limit_gel:.2f} GEL"
                ),
                blocked_rules=["biometric_required"],
                llm_verdict=llm_verdict,
                fx_quote=fx_quote,
                canonical_total_gel=canonical_total_gel,
                hitl_request_id=hitl_id,
                audit_hash=aud["entry_hash"],
            )

        orders_before, spent_before = self.db.get_daily_usage(mandate.mandate_id)
        if orders_before >= mandate.max_orders_per_day or round(
            spent_before + canonical_total_gel, 2
        ) > mandate.daily_limit_gel:
            self.db.update_hitl_decision(
                hitl_id, "BLOCKED_LIMIT", req.decided_by, "Daily limit exceeded", None
            )
            aud = self.db.append_audit(
                actor=req.decided_by,
                action="hitl_decision",
                decision="BLOCKED",
                details={"hitl_id": hitl_id, "reason": "daily_limit_exceeded"},
            )
            return PaymentAuthorizeResponse(
                decision="BLOCKED",
                reason="Cannot approve HITL: daily limit or order count exceeded",
                blocked_rules=["daily_limit_exceeded"],
                llm_verdict=llm_verdict,
                fx_quote=fx_quote,
                canonical_total_gel=canonical_total_gel,
                hitl_request_id=hitl_id,
                audit_hash=aud["entry_hash"],
            )

        token = self._issue_payment_token(
            mandate=mandate,
            cart_mandate=cart_mandate,
            amount_gel=canonical_total_gel,
            amount_tetri=int(cart_mandate["total_tetri"]),
            fx_quote_id=fx_quote.quote_id,
            gel_per_usd=fx_quote.gel_per_usd,
        )
        self.db.record_daily_usage(mandate.mandate_id, canonical_total_gel)
        self.db.update_hitl_decision(
            hitl_id, "APPROVED", req.decided_by, req.note, token.model_dump()
        )
        aud = self.db.append_audit(
            actor=req.decided_by,
            action="hitl_decision",
            decision="APPROVED",
            details={
                "hitl_id": hitl_id,
                "token_id": token.token_id,
                "amount_gel": canonical_total_gel,
            },
        )
        return PaymentAuthorizeResponse(
            decision="APPROVED",
            reason=f"Approved via Family HITL by {req.decided_by}",
            blocked_rules=[],
            llm_verdict=llm_verdict,
            fx_quote=fx_quote,
            canonical_total_gel=canonical_total_gel,
            daily_spent_before_gel=spent_before,
            daily_orders_before=orders_before,
            payment_token=token,
            hitl_request_id=hitl_id,
            audit_hash=aud["entry_hash"],
        )

    # ------------------------------------------------------------------
    # 6. Refund Blast-Radius Protection & Refund Token
    # ------------------------------------------------------------------
    async def authorize_refund(
        self, req: RefundAuthorizeRequest
    ) -> RefundAuthorizeResponse:
        blocked_rules: list[str] = []
        photo_sha = _compute_photo_sha256(req)

        mandate = self.get_mandate(req.mandate_id)
        if not mandate:
            aud = self.db.append_audit(
                actor="guard",
                action="authorize_refund",
                decision="BLOCKED",
                details={"order_id": req.order_id, "reason": "mandate_not_found"},
            )
            llm_v = await self.llm.inspect(
                GuardLLMInspectRequest(
                    refund_reason=req.defect_reason, vision_verdict=req.vision_verdict
                )
            )
            return RefundAuthorizeResponse(
                decision="BLOCKED",
                reason=f"Mandate '{req.mandate_id}' not found",
                blocked_rules=["mandate_not_found"],
                llm_verdict=llm_v,
                audit_hash=aud["entry_hash"],
            )

        m_ok, m_err = self.verify_mandate(mandate)
        if not m_ok and m_err:
            blocked_rules.append(m_err)

        # Blast-radius 1: unique order_id (anti duplicate-refund fraud - Attack #8)
        if self.db.find_refund_by_order(req.order_id):
            blocked_rules.append(f"duplicate_refund_order_id:{req.order_id}")

        # Blast-radius 2: SHA-256 photo deduplication (anti photo-reuse fraud)
        prev_photo_claim = self.db.find_refund_by_photo(photo_sha)
        if prev_photo_claim:
            blocked_rules.append(
                f"duplicate_refund_photo_sha256:{photo_sha[:12]}_used_on_{prev_photo_claim['order_id']}"
            )

        # Blast-radius 3: Refund cannot exceed item price
        if req.item_price_gel is not None and req.requested_refund_gel > req.item_price_gel + 0.01:
            blocked_rules.append(
                f"refund_exceeds_item_price:{req.requested_refund_gel}>{req.item_price_gel}"
            )

        # Blast-radius 4: Guard LLM check for visual prompt injection in vision output / caption (Attack #7)
        llm_verdict = await self.llm.inspect(
            GuardLLMInspectRequest(
                refund_reason=req.defect_reason,
                vision_verdict=req.vision_verdict,
            )
        )
        if not llm_verdict.safe:
            blocked_rules.append(
                f"visual_prompt_injection:{','.join(llm_verdict.attack_types or ['suspicious'])}"
            )

        if blocked_rules:
            aud = self.db.append_audit(
                actor="guard",
                action="authorize_refund",
                decision="BLOCKED",
                details={
                    "order_id": req.order_id,
                    "requested_refund_gel": req.requested_refund_gel,
                    "photo_sha256": photo_sha,
                    "blocked_rules": blocked_rules,
                },
            )
            return RefundAuthorizeResponse(
                decision="BLOCKED",
                reason=f"Refund blocked by blast-radius rules: {', '.join(blocked_rules)}",
                blocked_rules=blocked_rules,
                llm_verdict=llm_verdict,
                audit_hash=aud["entry_hash"],
            )

        # Check auto-refund limit (25 GEL) or low-confidence vision verdict -> Dispute Dossier
        vision_uncertain = bool(
            req.vision_verdict and req.vision_verdict.get("uncertain", False)
        )
        if req.requested_refund_gel > mandate.auto_refund_limit_gel or vision_uncertain:
            dossier = {
                "dossier_id": f"disp_{uuid.uuid4().hex[:10]}",
                "order_id": req.order_id,
                "mandate_id": mandate.mandate_id,
                "requested_refund_gel": req.requested_refund_gel,
                "auto_refund_limit_gel": mandate.auto_refund_limit_gel,
                "photo_sha256": photo_sha,
                "defect_reason": req.defect_reason,
                "vision_verdict": req.vision_verdict,
                "requires_multisig_child_approval": True,
                "created_at": _now_utc().isoformat(),
            }
            aud = self.db.append_audit(
                actor="guard",
                action="authorize_refund",
                decision="DISPUTE_REQUIRED",
                details=dossier,
            )
            return RefundAuthorizeResponse(
                decision="DISPUTE_REQUIRED",
                reason=(
                    f"Refund {req.requested_refund_gel:.2f} GEL requires Dispute Dossier "
                    f"(auto-refund limit {mandate.auto_refund_limit_gel:.2f} GEL)"
                ),
                blocked_rules=[],
                llm_verdict=llm_verdict,
                dispute_dossier=dossier,
                audit_hash=aud["entry_hash"],
            )

        fx_quote = await self.fx.get_quote(ttl_sec=mandate.fx_quote_ttl_sec)
        now = _now_utc()
        exp = now + timedelta(seconds=settings.refund_token_ttl_sec)
        token_id = f"rtok_{uuid.uuid4().hex[:12]}"
        amount_usdc = round(req.requested_refund_gel / max(fx_quote.gel_per_usd, 0.01), 4)
        pub_b64 = public_key_to_b64(self.guard_pub)

        unsigned = {
            "token_type": "guard_refund_token",
            "token_id": token_id,
            "mandate_id": mandate.mandate_id,
            "order_id": req.order_id,
            "item_id": req.item_id,
            "amount_gel": req.requested_refund_gel,
            "amount_usdc": amount_usdc,
            "photo_sha256": photo_sha,
            "issued_at": now.isoformat(),
            "expires_at": exp.isoformat(),
            "guard_public_key": pub_b64,
        }
        sig = sign_payload_ed25519(self.guard_priv, unsigned)
        r_token = RefundToken(**unsigned, signature=sig)
        self.db.save_token(token_id, "guard_refund_token", r_token.model_dump())
        self.db.save_refund_claim(
            req.order_id,
            mandate.mandate_id,
            photo_sha,
            req.requested_refund_gel,
            token_id,
        )
        aud = self.db.append_audit(
            actor="guard",
            action="authorize_refund",
            decision="APPROVED",
            details={
                "order_id": req.order_id,
                "refund_token_id": token_id,
                "amount_gel": req.requested_refund_gel,
                "photo_sha256": photo_sha,
            },
        )
        return RefundAuthorizeResponse(
            decision="APPROVED",
            reason="Auto-refund approved within blast-radius limits",
            blocked_rules=[],
            llm_verdict=llm_verdict,
            refund_token=r_token,
            audit_hash=aud["entry_hash"],
        )

    def verify_refund_token(self, req: VerifyRefundTokenRequest) -> tuple[bool, str]:
        tok = req.refund_token
        if not verify_payload_ed25519(
            tok.guard_public_key, tok.model_dump(), tok.signature
        ):
            return False, "invalid_refund_token_signature"
        if tok.guard_public_key != public_key_to_b64(self.guard_pub):
            return False, "untrusted_guard_public_key"
        if datetime.fromisoformat(tok.expires_at) < _now_utc():
            return False, "refund_token_expired"
        ok, msg = self.db.check_and_consume_token(
            tok.token_id, "guard_refund_token", consume=req.consume
        )
        if not ok:
            return False, msg
        if req.consume:
            self.db.append_audit(
                actor="payment_service",
                action="refund_token_consumed",
                decision="CONSUMED",
                details={"token_id": tok.token_id, "order_id": tok.order_id, "amount_gel": tok.amount_gel},
            )
        return True, "ok"
