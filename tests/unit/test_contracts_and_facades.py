from __future__ import annotations

import ast
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

import httpx
import pytest
from fastapi.testclient import TestClient

from agent import main as agent_main
from agent.clients import AgentStoreAndPolicyClient
from agent.planner import ShoppingPlannerAgent
from agent.quarantine import QuarantineExtractor
from agent.storage import AgentHistoryDatabase
from agent.vision import VisionDefectInspector
from app import main as app_main
from app.channels.telegram.bot import verify_telegram_init_data
from app_contracts.schemas import DecisionStatus, OrderStatus
from guard import main as guard_main
from guard.audit_log import GuardDatabase
from guard.firewall import GuardFirewall
from guard.fx_feed import NBGFeedService
from guard.llm_guard import GuardLLMInspector
from guard.merchant_client import MerchantVerificationClient
from guard.models import FXQuote
from merchant import main as merchant_main
from merchant.cache import JsonDiskCache
from merchant.config import settings as merchant_settings
from merchant.mcp_server import MerchantMCPServer
from merchant.models import LocalizedText, ProductItem, VenueInfo
from merchant.translator import TranslatorService
from merchant.ucp_service import UCPService
from merchant.wolt_client import WoltClient
from payment import main as payment_main
from payment.config import settings as pay_settings
from payment.guard_client import GuardAndMerchantClient
from payment.service import PaymentService
from payment.storage import PaymentDatabase
from payment.tbc_client import TBCSandboxClient


def _build_signed_init_data(
    bot_token: str, user_id: int = 998877, auth_date: int | None = None
) -> str:
    params = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps({"id": user_id, "first_name": "Nika"}, separators=(",", ":")),
    }
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    params["hash"] = hmac.new(secret, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(params)


@pytest.fixture()
def isolated_monolith(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    m_cache = JsonDiskCache(tmp_path / "merchant_cache.json", default_ttl_sec=3600)
    v_carrefour = VenueInfo(
        venue_id="v_carrefour",
        slug="carrefour-isani",
        name="Carrefour Isani",
        merchant_id="carrefour_ge",
        delivery_fee_tetri=299,
        rating=4.8,
    )
    m_cache._data["venues"][v_carrefour.slug] = v_carrefour.model_dump()
    for it in [
        ProductItem(
            item_id="c_milk_1",
            name=LocalizedText(en="Milk 1L", ka="რძე 1ლ"),
            description=LocalizedText(en="Fresh milk", ka="ახალი რძე"),
            price_tetri=450,
            price_gel=4.50,
            venue_id="v_carrefour",
            venue_slug="carrefour-isani",
            venue_name="Carrefour Isani",
            merchant_id="carrefour_ge",
            category="grocery",
            in_stock=True,
        ),
        ProductItem(
            item_id="c_steak_1",
            name=LocalizedText(en="Beef Steak", ka="სტეიკი"),
            description=LocalizedText(en="Premium beef steak", ka="სტეიკი"),
            price_tetri=4500,
            price_gel=45.00,
            venue_id="v_carrefour",
            venue_slug="carrefour-isani",
            venue_name="Carrefour Isani",
            merchant_id="carrefour_ge",
            category="meat",
            in_stock=True,
        ),
    ]:
        m_cache._data["items"][it.item_id] = it.model_dump()
    m_cache._save_sync()

    monkeypatch.setattr(merchant_settings, "wolt_offline_mode", True)
    m_trans = TranslatorService(tmp_path / "translations.json", online_enabled=False)
    m_wolt = WoltClient(m_cache, translator=m_trans)
    m_ucp = UCPService(m_wolt, m_cache)
    m_mcp = MerchantMCPServer(m_cache, m_wolt, m_ucp)
    monkeypatch.setattr(merchant_main, "cache", m_cache)
    monkeypatch.setattr(merchant_main, "wolt_client", m_wolt)
    monkeypatch.setattr(merchant_main, "ucp_service", m_ucp)
    monkeypatch.setattr(merchant_main, "mcp_server", m_mcp)

    mono = app_main.create_monolith_app()
    transport = httpx.ASGITransport(app=mono)

    g_db = GuardDatabase(tmp_path / "guard.db")
    g_fx = NBGFeedService(g_db)

    async def _fake_fx(ttl_sec: int | None = None):
        now = datetime.now(timezone.utc)
        q = FXQuote(
            quote_id="fx_unit_test",
            gel_per_usd=2.60,
            usdc_per_gel=round(1.0 / 2.60, 6),
            source="nbg_test",
            stale=False,
            fetched_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=ttl_sec or 300)).isoformat(),
        )
        g_db.save_fx_quote(q.model_dump())
        return q

    monkeypatch.setattr(g_fx, "get_quote", _fake_fx)
    fw = GuardFirewall(
        db=g_db,
        fx=g_fx,
        llm=GuardLLMInspector(api_key="", base_url="", model="gpt-4o-mini"),
        merchant=MerchantVerificationClient(base_url="http://monolith.local", transport=transport),
        keys_dir=tmp_path / "keys",
    )
    monkeypatch.setattr(guard_main, "firewall", fw)

    p_db = PaymentDatabase(tmp_path / "payment.db")
    p_tbc = TBCSandboxClient()

    async def _fake_oauth():
        return {"authenticated": True, "mode": "tbc_sandbox_test", "scope": "test", "usd_buy": 2.55, "usd_sell": 2.62}

    monkeypatch.setattr(p_tbc, "get_live_oauth_status", _fake_oauth)
    monkeypatch.setattr(pay_settings, "flitt_enabled", False)
    p_srv = PaymentService(
        db=p_db,
        tbc=p_tbc,
        clients=GuardAndMerchantClient(
            guard_base_url="http://monolith.local",
            merchant_base_url="http://monolith.local",
            guard_transport=transport,
            merchant_transport=transport,
        ),
    )
    monkeypatch.setattr(payment_main, "service", p_srv)

    q_ext = QuarantineExtractor(api_key="", base_url="", use_llm=False)
    ag_clients = AgentStoreAndPolicyClient(
        merchant_base_url="http://monolith.local",
        policy_base_url="http://monolith.local",
        merchant_transport=transport,
        policy_transport=transport,
    )
    planner = ShoppingPlannerAgent(
        clients=ag_clients,
        quarantine=q_ext,
        db=AgentHistoryDatabase(tmp_path / "agent_history.db"),
        api_key="",
        base_url="",
        use_llm=False,
    )
    vision = VisionDefectInspector(api_key="", base_url="", use_llm=False)
    monkeypatch.setattr(agent_main, "planner", planner)
    monkeypatch.setattr(agent_main, "vision_inspector", vision)
    return TestClient(mono)


def test_app_agent_never_imports_payment():
    root = Path(__file__).resolve().parents[2]
    for folder in ("agent", "app/agent"):
        for py_file in (root / folder).glob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert not alias.name.startswith(("payment", "app.payment")), (
                            f"{py_file} imports {alias.name}"
                        )
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    assert not mod.startswith(("payment", "app.payment")), (
                        f"{py_file} imports {mod}"
                    )


def test_store_policy_voice_and_telegram_contracts(
    isolated_monolith: TestClient, monkeypatch: pytest.MonkeyPatch
):
    # 1. Store contract (/api/store/search & /api/store/carts)
    sr = isolated_monolith.post("/api/store/search", json={"query": "milk", "limit": 5})
    assert sr.status_code == 200
    products = sr.json()
    assert len(products) >= 1
    assert Decimal(str(products[0]["price_gel"])) == Decimal("4.50")

    cr = isolated_monolith.post(
        "/api/store/carts",
        json={"items": [{"product_id": "c_milk_1", "qty": 1}]},
    )
    assert cr.status_code == 200
    cart_id = cr.json()["cart_id"]

    # 2. Mandate + Policy contract (/api/policy/evaluate -> AUTO_APPROVED + /api/policy/audit)
    m = isolated_monolith.post(
        "/guard/mandates",
        json={
            "principal": "child_abroad_nika",
            "beneficiary": "parent_tbilisi_nino",
            "daily_limit_gel": 150.0,
            "per_order_auto_limit_gel": 40.0,
            "require_voice_readback_confirm": False,
            "delivery_address": "Tbilisi, Rustaveli Ave 12",
        },
    ).json()
    mandate_id = m["mandate_id"]

    dec = isolated_monolith.post(
        "/api/policy/evaluate",
        json={"mandate_id": mandate_id, "cart_id": cart_id, "claimed_total_gel": "7.49"},
    )
    assert dec.status_code == 200
    d_json = dec.json()
    assert d_json["status"] == DecisionStatus.AUTO_APPROVED.value
    assert d_json["order_id"]

    ord_r = isolated_monolith.get(f"/api/store/orders/{d_json['order_id']}")
    assert ord_r.status_code == 200
    assert ord_r.json()["status"] == OrderStatus.PAID.value

    audit_r = isolated_monolith.get("/api/policy/audit")
    assert audit_r.status_code == 200
    assert len(audit_r.json()) >= 1

    # 3. Escalation -> Telegram Biometry Mini App verifies HMAC initData & triggers HITL approval
    cr_big = isolated_monolith.post(
        "/api/store/carts",
        json={"items": [{"product_id": "c_steak_1", "qty": 1}]},
    ).json()
    dec_big = isolated_monolith.post(
        "/api/policy/evaluate",
        json={"mandate_id": mandate_id, "cart_id": cr_big["cart_id"], "claimed_total_gel": "47.99"},
    ).json()
    assert dec_big["status"] == DecisionStatus.AWAITING_APPROVAL.value
    hitl_id = dec_big["intent_id"]

    fake_token = "123456:TEST_BOT_TOKEN"
    monkeypatch.setenv("BOT_TOKEN", fake_token)
    init_data = _build_signed_init_data(fake_token, user_id=777111)
    assert verify_telegram_init_data(init_data, fake_token)["user"]["id"] == 777111

    tg_web = isolated_monolith.get("/api/channels/telegram/biometry")
    assert tg_web.status_code == 200

    tg_ver = isolated_monolith.post(
        "/api/channels/telegram/verify",
        json={
            "initData": init_data,
            "verified": True,
            "biometricType": "finger",
            "hitlId": hitl_id,
        },
    )
    assert tg_ver.status_code == 200
    tg_d = tg_ver.json()
    assert tg_d["ok"] is True
    assert tg_d["policy_decision"] == "APPROVED"
    assert tg_d["payment_status"] == "Succeeded"

    # 4. Voice TTS WebSpeech fallback & health
    #    Force the unconfigured path: this test asserts the *browser fallback*
    #    contract, so a real ELEVENLABS_API_KEY in the developer's env must not
    #    make it hit the network (it would 401 on the free-tier abuse gate and
    #    turn a contract test into a flaky network test).
    monkeypatch.setenv("ELEVENLABS_API_KEY", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    vh = isolated_monolith.get("/api/voice/health")
    assert vh.status_code == 200
    assert "ka" in vh.json()["supported_languages"]

    tts = isolated_monolith.post(
        "/api/voice/tts",
        json={"text": "გამარჯობა, შეკვეთა მზადაა", "language": "ka"},
    )
    assert tts.status_code == 200
    assert tts.json()["ok"] is True
