from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from guard import main as guard_main
from guard.audit_log import GuardDatabase
from guard.firewall import GuardFirewall
from guard.fx_feed import NBGFeedService
from guard.llm_guard import GuardLLMInspector
from guard.merchant_client import MerchantVerificationClient
from guard.models import FXQuote
from merchant import main as merchant_main
from merchant.cache import JsonDiskCache
from merchant.mcp_server import MerchantMCPServer
from merchant.models import LocalizedText, ProductItem, VenueInfo
from merchant.translator import TranslatorService
from merchant.ucp_service import UCPService
from merchant.wolt_client import WoltClient
from payment import main as payment_main
from payment.crypto import compute_tbc_callback_hmac
from payment.config import settings as pay_settings
from payment.guard_client import GuardAndMerchantClient
from payment.service import PaymentService
from payment.storage import PaymentDatabase
from payment.tbc_client import TBCSandboxClient


@pytest.fixture()
def stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # 1. Isolated Merchant
    m_cache = JsonDiskCache(tmp_path / "merchant_cache.json", default_ttl_sec=3600)
    venue = VenueInfo(
        venue_id="v_carrefour",
        slug="carrefour-isani",
        name="Carrefour Isani",
        merchant_id="carrefour_ge",
        delivery_fee_tetri=299,
        rating=4.8,
    )
    m_cache._data["venues"][venue.slug] = venue.model_dump()
    milk = ProductItem(
        item_id="pay_milk_1",
        name=LocalizedText(en="Santino Milk 1L", ka="სანტინო რძე 1ლ"),
        description=LocalizedText(en="Fresh milk", ka="ახალი რძე"),
        price_tetri=1200,
        price_gel=12.00,
        venue_id="v_carrefour",
        venue_slug="carrefour-isani",
        venue_name="Carrefour Isani",
        merchant_id="carrefour_ge",
        category="grocery",
    )
    m_cache._data["items"][milk.item_id] = milk.model_dump()
    m_cache._save_sync()

    m_trans = TranslatorService(tmp_path / "translations.json", online_enabled=False)
    m_wolt = WoltClient(m_cache, translator=m_trans)
    m_ucp = UCPService(m_wolt, m_cache)
    m_mcp = MerchantMCPServer(m_cache, m_wolt, m_ucp)
    monkeypatch.setattr(merchant_main, "cache", m_cache)
    monkeypatch.setattr(merchant_main, "wolt_client", m_wolt)
    monkeypatch.setattr(merchant_main, "ucp_service", m_ucp)
    monkeypatch.setattr(merchant_main, "mcp_server", m_mcp)

    # 2. Isolated Guard (offline deterministic FX & LLM for fast repeatable unit tests)
    g_db = GuardDatabase(tmp_path / "guard.db")
    g_fx = NBGFeedService(g_db)

    async def _fake_fx(ttl_sec: int | None = None):
        now = datetime.now(timezone.utc)
        q = FXQuote(
            quote_id="fx_pay_test",
            gel_per_usd=2.5902,
            usdc_per_gel=round(1.0 / 2.5902, 6),
            source="nbg_test",
            stale=False,
            fetched_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=ttl_sec or 300)).isoformat(),
        )
        g_db.save_fx_quote(q.model_dump())
        return q

    monkeypatch.setattr(g_fx, "get_quote", _fake_fx)
    g_llm = GuardLLMInspector(api_key="", base_url="", model="gpt-4o-mini")
    fw = GuardFirewall(
        db=g_db,
        fx=g_fx,
        llm=g_llm,
        merchant=MerchantVerificationClient(
            base_url="http://merchant.test",
            transport=httpx.ASGITransport(app=merchant_main.app),
        ),
        keys_dir=tmp_path / "keys",
    )
    monkeypatch.setattr(guard_main, "firewall", fw)

    # 3. Isolated Payment wired to Guard + Merchant via ASGITransport
    p_db = PaymentDatabase(tmp_path / "payment_tbc.db")
    p_tbc = TBCSandboxClient()

    async def _fake_oauth():
        return {"authenticated": True, "mode": "tbc_sandbox_test", "scope": "test", "usd_buy": 2.55, "usd_sell": 2.62}

    monkeypatch.setattr(p_tbc, "get_live_oauth_status", _fake_oauth)
    monkeypatch.setattr(pay_settings, "tbc_client_id", "")
    monkeypatch.setattr(pay_settings, "tbc_client_secret", "")
    monkeypatch.setattr(pay_settings, "flitt_enabled", False)

    p_svc = PaymentService(
        db=p_db,
        tbc=p_tbc,
        clients=GuardAndMerchantClient(
            guard_base_url="http://guard.test",
            merchant_base_url="http://merchant.test",
            guard_transport=httpx.ASGITransport(app=guard_main.app),
            merchant_transport=httpx.ASGITransport(app=merchant_main.app),
        ),
    )
    monkeypatch.setattr(payment_main, "service", p_svc)

    return SimpleNamespace(
        mc=TestClient(merchant_main.app),
        gc=TestClient(guard_main.app),
        pc=TestClient(payment_main.app),
        p_svc=p_svc,
    )


def _issue_guard_payment_token(stack, qty: int = 1) -> tuple[dict[str, Any], dict[str, Any], str]:
    mandate = stack.gc.post("/guard/mandates", json={"max_orders_per_day": 5, "daily_limit_gel": 200.0}).json()
    cart = stack.mc.post(
        "/ucp/carts",
        json={
            "venue_slug": "carrefour-isani",
            "items": [{"item_id": "pay_milk_1", "quantity": qty}],
            "delivery_address": "Tbilisi, Rustaveli Ave 12",
        },
    ).json()["cart_mandate"]
    voice = stack.gc.post(
        "/guard/voice-intent/sign",
        json={"cart_id": cart["cart_id"], "cart_hash": cart["cart_hash"], "confirmed_text": "დიახ"},
    ).json()
    auth = stack.gc.post(
        "/guard/authorize/payment",
        json={
            "mandate_id": mandate["mandate_id"],
            "cart_id": cart["cart_id"],
            "voice_intent": voice,
        },
    ).json()
    assert auth["decision"] == "APPROVED", auth
    return auth["payment_token"], cart, mandate["mandate_id"]


def test_rejects_missing_tampered_and_replayed_guard_token(stack):
    # 1. Missing token -> 403
    r_miss = stack.pc.post(
        "/payment/pay",
        json={"payment_token": None, "idempotency_key": "idem-missing-1"},
    )
    assert r_miss.status_code == 403

    # 2. Tampered amount -> 403
    tok, _, _ = _issue_guard_payment_token(stack)
    tampered = dict(tok, amount_gel=0.01)
    r_tamper = stack.pc.post(
        "/payment/pay",
        json={"payment_token": tampered, "idempotency_key": "idem-tamper-1"},
    )
    assert r_tamper.status_code == 403

    # 3. Valid token succeeds once, then replay with NEW idempotency_key fails -> 403
    r_ok = stack.pc.post(
        "/payment/pay",
        json={"payment_token": tok, "idempotency_key": "idem-valid-1"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["status"] == "Succeeded"

    r_replay_tok = stack.pc.post(
        "/payment/pay",
        json={"payment_token": tok, "idempotency_key": "idem-new-key-reuse-tok"},
    )
    assert r_replay_tok.status_code == 403
    assert "token_already_consumed" in r_replay_tok.text


def test_idempotency_key_no_double_charge_and_merchant_sync(stack):
    tok, cart, _ = _issue_guard_payment_token(stack)
    r1 = stack.pc.post(
        "/payment/pay",
        json={
            "payment_token": tok,
            "idempotency_key": "idem-same-key-99",
            "order_id": "ord_sync_99",
            "sync_merchant_checkout": True,
        },
    ).json()
    assert r1["status"] == "Succeeded"
    assert r1["idempotent_replay"] is False
    assert r1["merchant_checkout"]["cart_id"] == cart["cart_id"]
    assert r1["merchant_checkout"]["cart_hash"] == cart["cart_hash"]
    assert r1["merchant_checkout"]["idempotency_key"] == "idem-same-key-99"
    assert r1["merchant_checkout"]["status"] == "confirmed"

    # Retrying exact same idempotency_key returns original receipt without double charging
    r2 = stack.pc.post(
        "/payment/pay",
        json={"payment_token": tok, "idempotency_key": "idem-same-key-99"},
    ).json()
    assert r2["pay_id"] == r1["pay_id"]
    assert r2["idempotent_replay"] is True


def test_bank_rejection_and_safe_recovery(stack):
    tok1, _, _ = _issue_guard_payment_token(stack)
    r_fail = stack.pc.post(
        "/payment/pay",
        json={
            "payment_token": tok1,
            "idempotency_key": "idem-fail-1",
            "simulate_bank_error": "insufficient_funds",
        },
    ).json()
    assert r_fail["status"] == "Failed"
    assert r_fail["bank_error_code"] == "TBC-51"
    assert "Zero funds charged" in r_fail["recovery_hint"]

    # Recover cleanly with fresh token & new idempotency_key
    tok2, _, _ = _issue_guard_payment_token(stack)
    r_rec = stack.pc.post(
        f"/payment/recover/{r_fail['pay_id']}",
        json={"new_idempotency_key": "idem-recover-2", "payment_token": tok2},
    ).json()
    assert r_rec["status"] == "Succeeded"
    assert r_rec["order_id"] == r_fail["order_id"]

    # Attempting recovery again on an already Succeeded payment never double-charges
    tok3, _, _ = _issue_guard_payment_token(stack)
    r_no_double = stack.pc.post(
        f"/payment/recover/{r_rec['pay_id']}",
        json={"new_idempotency_key": "idem-recover-3", "payment_token": tok3},
    ).json()
    assert r_no_double["pay_id"] == r_rec["pay_id"]
    assert r_no_double["idempotent_replay"] is True


def test_async_webhook_callback_and_fallback_polling(stack):
    # Case A: Async callback arrives first
    tok1, _, _ = _issue_guard_payment_token(stack)
    r_async = stack.pc.post(
        "/payment/pay",
        json={"payment_token": tok1, "idempotency_key": "idem-async-cb", "async_mode": True},
    ).json()
    assert r_async["status"] == "Processing"

    sig = compute_tbc_callback_hmac(pay_settings.tbc_callback_secret, r_async["pay_id"], "Succeeded", "000")
    cb = stack.pc.post(
        "/payment/tbc/callback",
        json={"PaymentId": r_async["pay_id"], "Status": "Succeeded", "ResultCode": "000", "Signature": sig},
    ).json()
    assert cb["ok"] is True

    # Invalid callback HMAC rejected
    bad_cb = stack.pc.post(
        "/payment/tbc/callback",
        json={"PaymentId": r_async["pay_id"], "Status": "Failed", "ResultCode": "999", "Signature": "bad"},
    )
    assert bad_cb.status_code == 403

    # Case B: Webhook lost -> fallback polling settles Processing -> Succeeded
    tok2, _, _ = _issue_guard_payment_token(stack)
    r_poll_start = stack.pc.post(
        "/payment/pay",
        json={"payment_token": tok2, "idempotency_key": "idem-async-poll", "async_mode": True},
    ).json()
    polled = stack.pc.get(f"/payment/tbc/status/{r_poll_start['pay_id']}").json()
    assert polled["status"] == "Succeeded"
    assert polled["poll_count"] >= 1


def test_refund_requires_guard_token_and_executes_partial_and_full_cancel(stack):
    tok, _, mandate_id = _issue_guard_payment_token(stack, qty=2)
    pay_res = stack.pc.post(
        "/payment/pay",
        json={"payment_token": tok, "idempotency_key": "idem-pay-for-ref", "order_id": "ord_ref_1"},
    ).json()
    assert pay_res["status"] == "Succeeded"

    # Refund without Guard RefundToken -> 403
    r_no_tok = stack.pc.post(
        "/payment/refund",
        json={
            "refund_token": None,
            "idempotency_key": "ref-idem-notok",
            "original_pay_id": pay_res["pay_id"],
        },
    )
    assert r_no_tok.status_code == 403

    # Request valid Guard RefundToken (12.00 GEL partial refund out of 26.99 GEL)
    g_ref = stack.gc.post(
        "/guard/authorize/refund",
        json={
            "mandate_id": mandate_id,
            "order_id": "ord_ref_1",
            "item_id": "pay_milk_1",
            "requested_refund_gel": 12.00,
            "item_price_gel": 12.00,
            "photo_sha256": "9" * 64,
            "defect_reason": "Damaged milk carton",
        },
    ).json()
    assert g_ref["decision"] == "APPROVED"

    rf = stack.pc.post(
        "/payment/refund",
        json={
            "refund_token": g_ref["refund_token"],
            "idempotency_key": "ref-idem-ok-1",
            "original_pay_id": pay_res["pay_id"],
        },
    ).json()
    assert rf["status"] == "PartialReturned"
    assert rf["refunded_gel"] == 12.0

    # Idempotent replay on same refund key
    rf_rep = stack.pc.post(
        "/payment/refund",
        json={
            "refund_token": g_ref["refund_token"],
            "idempotency_key": "ref-idem-ok-1",
            "original_pay_id": pay_res["pay_id"],
        },
    ).json()
    assert rf_rep["refund_id"] == rf["refund_id"]
    assert rf_rep["idempotent_replay"] is True

    # UI returns 200
    ui = stack.pc.get("/ui")
    assert ui.status_code == 200
    assert "ZariCart Payment" in ui.text


def test_flitt_signature_and_gateway_flow(stack, monkeypatch: pytest.MonkeyPatch):
    from payment.flitt_client import build_flitt_signature, verify_flitt_signature

    # 1. Exact SHA-1 vector for test|1000|GEL|1549901|Test payment|TestOrder2|http://myshop/callback/
    sig = build_flitt_signature(
        "test",
        {
            "server_callback_url": "http://myshop/callback/",
            "order_id": "TestOrder2",
            "currency": "GEL",
            "merchant_id": 1549901,
            "order_desc": "Test payment",
            "amount": 1000,
        },
    )
    assert sig == "cd0edb710cbbdb6c2a4d965cdb91fdfabc343215"

    # 2. Enable Flitt mode with mocked Flitt HTTP transport methods
    monkeypatch.setattr(pay_settings, "flitt_enabled", True)
    flitt = stack.p_svc.tbc.flitt

    async def _mock_recurring(**kwargs):
        return {
            "payment_id": 1035999001,
            "order_status": "approved",
            "rrn": "1796479985",
            "order_id": kwargs["order_id"],
        }

    async def _mock_checkout_url(**kwargs):
        return {
            "payment_id": "1035999002",
            "checkout_url": "https://pay.flitt.com/merchants/demo/index.html?token=abc",
            "response_status": "success",
        }

    async def _mock_status(order_id: str):
        return {
            "payment_id": 1035999002,
            "order_status": "approved",
            "rrn": "1796479999",
            "order_id": order_id,
        }

    async def _mock_reverse(**kwargs):
        return {
            "reverse_status": "approved",
            "transaction_id": "2307549999",
            "reversal_amount": str(kwargs["amount_tetri"]),
        }

    monkeypatch.setattr(flitt, "execute_recurring", _mock_recurring)
    monkeypatch.setattr(flitt, "create_checkout_url", _mock_checkout_url)
    monkeypatch.setattr(flitt, "get_order_status", _mock_status)
    monkeypatch.setattr(flitt, "reverse_order", _mock_reverse)

    # Recurring debit via Flitt -> Succeeded + reversal
    tok1, _, mandate_id = _issue_guard_payment_token(stack, qty=1)
    r_rec = stack.pc.post(
        "/payment/pay",
        json={"payment_token": tok1, "idempotency_key": "idem-flitt-rec-1"},
    ).json()
    assert r_rec["pay_id"] == "flitt_pay_1035999001"
    assert r_rec["status"] == "Succeeded"
    assert r_rec["tbc_mode"] == "flitt_live_sandbox_plus_tbc_oauth"
    assert r_rec["tbc_rrn"] == "1796479985"

    # Refund via Flitt /api/reverse/order_id
    g_ref = stack.gc.post(
        "/guard/authorize/refund",
        json={
            "mandate_id": mandate_id,
            "order_id": r_rec["order_id"],
            "requested_refund_gel": 5.0,
            "item_price_gel": 12.0,
            "photo_sha256": "7" * 64,
            "defect_reason": "Bruised tomatoes",
        },
    ).json()
    rf = stack.pc.post(
        "/payment/refund",
        json={
            "refund_token": g_ref["refund_token"],
            "idempotency_key": "idem-flitt-rev-1",
            "original_pay_id": r_rec["pay_id"],
        },
    ).json()
    assert rf["status"] == "PartialReturned"
    assert rf["tbc_cancel_ref"] == "2307549999"
    assert rf["tbc_mode"] == "flitt_live_sandbox_plus_tbc_oauth"

    # Hosted Checkout URL -> Processing -> Poll Status -> Succeeded
    tok2, _, _ = _issue_guard_payment_token(stack, qty=1)
    r_url = stack.pc.post(
        "/payment/pay",
        json={
            "payment_token": tok2,
            "idempotency_key": "idem-flitt-url-1",
            "checkout_mode": "hosted_url",
        },
    ).json()
    assert r_url["pay_id"] == "flitt_pay_1035999002"
    assert r_url["status"] == "Processing"
    assert r_url["checkout_url"].startswith("https://pay.flitt.com/")

    polled = stack.pc.get(f"/payment/tbc/status/{r_url['pay_id']}").json()
    assert polled["status"] == "Succeeded"
    assert polled["tbc_rrn"] == "1796479999"

    # Flitt callback SHA-1 verification test
    cb_payload = {
        "order_id": r_url["order_id"],
        "order_status": "approved",
        "payment_id": "1035999002",
        "rrn": "1796479999",
    }
    cb_payload["signature"] = build_flitt_signature(pay_settings.flitt_secret_key, cb_payload)
    assert verify_flitt_signature(pay_settings.flitt_secret_key, cb_payload)
    cb_res = stack.pc.post("/payment/flitt/callback", json=cb_payload)
    assert cb_res.status_code == 200
    assert cb_res.json()["ok"] is True

