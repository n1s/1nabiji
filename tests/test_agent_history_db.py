from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from agent import main as agent_main
from agent.clients import AgentStoreAndPolicyClient
from agent.planner import ShoppingPlannerAgent
from agent.quarantine import QuarantineExtractor
from agent.storage import AgentHistoryDatabase
from app import main as app_main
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
from payment.guard_client import GuardAndMerchantClient
from payment.service import PaymentService
from payment.storage import PaymentDatabase
from payment.tbc_client import TBCSandboxClient


def _build_planner(tmp_path: Path, transport: httpx.ASGITransport, db_path: Path) -> ShoppingPlannerAgent:
    return ShoppingPlannerAgent(
        clients=AgentStoreAndPolicyClient(
            merchant_base_url="http://monolith.local",
            policy_base_url="http://monolith.local",
            merchant_transport=transport,
            policy_transport=transport,
        ),
        quarantine=QuarantineExtractor(api_key="", base_url="", use_llm=False),
        db=AgentHistoryDatabase(db_path),
        api_key="",
        base_url="",
        model="deterministic-planner",
        use_llm=False,
    )


@pytest.fixture()
def history_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    m_cache = JsonDiskCache(tmp_path / "merchant_cache.json", default_ttl_sec=3600)
    v_cf = VenueInfo(
        venue_id="v_carrefour",
        slug="carrefour-isani",
        name="Carrefour Isani",
        merchant_id="carrefour_ge",
        delivery_fee_tetri=299,
        rating=4.8,
    )
    m_cache._data["venues"][v_cf.slug] = v_cf.model_dump()
    for it in [
        ProductItem(
            item_id="hist_bread_1",
            name=LocalizedText(en="Georgian White Bread 400g", ka="ქართული თეთრი პური 400გ"),
            description=LocalizedText(en="White bread", ka="თეთრი პური"),
            price_tetri=150,
            price_gel=1.50,
            venue_id="v_carrefour",
            venue_slug="carrefour-isani",
            venue_name="Carrefour Isani",
            merchant_id="carrefour_ge",
            category="bakery",
            unit_size="400 g",
            in_stock=True,
        ),
        ProductItem(
            item_id="hist_eggs_1",
            name=LocalizedText(en="Koda Chicken Eggs 10pcs", ka="კოდა კვერცხი 10ც"),
            description=LocalizedText(en="Fresh eggs", ka="ახალი კვერცხი"),
            price_tetri=520,
            price_gel=5.20,
            venue_id="v_carrefour",
            venue_slug="carrefour-isani",
            venue_name="Carrefour Isani",
            merchant_id="carrefour_ge",
            category="dairy",
            unit_size="10 pcs",
            in_stock=True,
        ),
    ]:
        m_cache._data["items"][it.item_id] = it.model_dump()
    m_cache._save_sync()

    from merchant.config import settings as merchant_settings

    monkeypatch.setattr(merchant_settings, "wolt_offline_mode", True)
    m_trans = TranslatorService(tmp_path / "translations.json", online_enabled=False)
    m_wolt = WoltClient(m_cache, translator=m_trans)
    ucp = UCPService(m_wolt, m_cache)
    mcp = MerchantMCPServer(m_cache, m_wolt, ucp)
    monkeypatch.setattr(merchant_main, "cache", m_cache)
    monkeypatch.setattr(merchant_main, "wolt_client", m_wolt)
    monkeypatch.setattr(merchant_main, "ucp_service", ucp)
    monkeypatch.setattr(merchant_main, "mcp_server", mcp)

    mono = app_main.create_monolith_app()
    transport = httpx.ASGITransport(app=mono)

    g_db = GuardDatabase(tmp_path / "guard.db")
    g_fx = NBGFeedService(g_db)

    async def _fake_fx(ttl_sec: int | None = None) -> FXQuote:
        now = datetime.now(timezone.utc)
        q = FXQuote(
            quote_id="fx_hist_test",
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
    fw = GuardFirewall(
        db=g_db,
        fx=g_fx,
        llm=GuardLLMInspector(api_key="", base_url="", model="gpt-4o-mini"),
        merchant=MerchantVerificationClient(base_url="http://monolith.local", transport=transport),
        keys_dir=tmp_path / "keys",
    )
    monkeypatch.setattr(guard_main, "firewall", fw)

    p_db = PaymentDatabase(tmp_path / "payment.db")
    from payment.config import settings as pay_settings

    monkeypatch.setattr(pay_settings, "flitt_enabled", False)
    p_srv = PaymentService(
        db=p_db,
        tbc=TBCSandboxClient(),
        clients=GuardAndMerchantClient(
            guard_base_url="http://monolith.local",
            merchant_base_url="http://monolith.local",
            guard_transport=transport,
            merchant_transport=transport,
        ),
    )
    monkeypatch.setattr(payment_main, "service", p_srv)

    db_path = tmp_path / "agent_history.db"
    planner = _build_planner(tmp_path, transport, db_path)
    monkeypatch.setattr(agent_main, "planner", planner)

    return {
        "client": TestClient(mono),
        "tmp_path": tmp_path,
        "transport": transport,
        "db_path": db_path,
        "monkeypatch": monkeypatch,
    }


def test_sqlite_persists_conversations_and_survives_server_restart(history_env):
    client: TestClient = history_env["client"]
    tmp_path: Path = history_env["tmp_path"]
    transport: httpx.ASGITransport = history_env["transport"]
    db_path: Path = history_env["db_path"]
    monkeypatch: pytest.MonkeyPatch = history_env["monkeypatch"]

    # Turn 1: parent asks for white bread
    r1 = client.post(
        "/agent/chat",
        json={
            "session_id": "sess_restart_test",
            "message": "I want white bread",
            "language": "en",
            "channel": "web_chat",
            "preferred_rail": "tbc_sandbox_gel",
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["awaiting_confirmation"] is True
    assert d1["basket"]["lines"][0]["item_id"] == "hist_bread_1"

    # Verify SQLite recorded both user and assistant messages
    hist1 = client.get("/agent/history/sess_restart_test")
    assert hist1.status_code == 200
    hd1 = hist1.json()
    assert hd1["exists"] is True
    assert hd1["session"]["message_count"] == 2
    assert hd1["session"]["has_pending_basket"] is True
    assert [m["role"] for m in hd1["messages"]] == ["user", "assistant"]
    assert hd1["messages"][0]["text"] == "I want white bread"
    assert hd1["messages"][1]["latency_ms"] >= 1

    # Simulate FULL server process restart: fresh ShoppingPlannerAgent with empty in-memory sessions
    restarted_planner = _build_planner(tmp_path, transport, db_path)
    assert restarted_planner.sessions == {}
    monkeypatch.setattr(agent_main, "planner", restarted_planner)

    # /agent/sessions/{id} and /api/agent/sessions/{id} must hydrate seamlessly from SQLite
    sess_res = client.get("/api/agent/sessions/sess_restart_test")
    assert sess_res.status_code == 200
    sd = sess_res.json()
    assert sd["exists"] is True
    assert sd["message_count"] == 2
    assert sd["pending_basket"]["cart_id"] == d1["basket"]["cart_id"]

    # Turn 2 after restart: "add eggs" must KEEP bread + ADD eggs!
    r2 = client.post(
        "/agent/chat",
        json={
            "session_id": "sess_restart_test",
            "message": "add eggs",
            "language": "en",
            "preferred_rail": "tbc_sandbox_gel",
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    item_ids = {line["item_id"] for line in d2["basket"]["lines"]}
    assert item_ids == {"hist_bread_1", "hist_eggs_1"}

    # Turn 3 after restart: confirm and pay
    r3 = client.post(
        "/agent/chat",
        json={
            "session_id": "sess_restart_test",
            "message": "yes",
            "language": "en",
            "preferred_rail": "tbc_sandbox_gel",
        },
    )
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["policy_decision"] == "APPROVED"
    assert d3["order_id"]

    # Verify full 6-message transcript via /api/agent/history/{session_id}
    hist_final = client.get("/api/agent/history/sess_restart_test").json()
    assert hist_final["session"]["message_count"] == 6
    assert hist_final["session"]["last_order_id"] == d3["order_id"]
    assert hist_final["messages"][-1]["order_id"] == d3["order_id"]
    assert hist_final["messages"][-1]["policy_decision"] == "APPROVED"


def test_phone_call_channel_metadata_and_auto_phone_resume(history_env):
    client: TestClient = history_env["client"]

    # First phone call turn with session_id="auto_phone"
    p1 = client.post(
        "/api/agent/chat",
        json={
            "session_id": "auto_phone",
            "channel": "phone_call",
            "caller_phone": "+995555998877",
            "raw_stt_text": "მინდა თეთრი პური",
            "audio_path": "/var/calls/call_001_turn1.wav",
            "message": "მინდა თეთრი პური",
            "language": "ka",
            "preferred_rail": "tbc_sandbox_gel",
        },
    )
    assert p1.status_code == 200
    d1 = p1.json()
    sid = d1["session_id"]
    assert sid.startswith("phone_")

    # Second phone call turn using auto_phone with same caller_phone resumes SAME session
    p2 = client.post(
        "/api/agent/chat",
        json={
            "session_id": "auto_phone",
            "channel": "phone_call",
            "caller_phone": "+995555998877",
            "raw_stt_text": "დაამატე კვერცხი",
            "audio_path": "/var/calls/call_001_turn2.wav",
            "message": "დაამატე კვერცხი",
            "language": "ka",
            "preferred_rail": "tbc_sandbox_gel",
        },
    )
    assert p2.status_code == 200
    d2 = p2.json()
    assert d2["session_id"] == sid
    assert {l["item_id"] for l in d2["basket"]["lines"]} == {"hist_bread_1", "hist_eggs_1"}

    # Filter /agent/history by channel & caller_phone
    listed = client.get("/agent/history", params={"channel": "phone_call", "caller_phone": "+995555998877"})
    assert listed.status_code == 200
    sessions = listed.json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == sid
    assert sessions[0]["channel"] == "phone_call"
    assert sessions[0]["caller_phone"] == "+995555998877"
    assert sessions[0]["message_count"] == 4

    transcript = client.get(f"/agent/history/{sid}").json()
    user_msgs = [m for m in transcript["messages"] if m["role"] == "user"]
    assert user_msgs[0]["raw_stt_text"] == "მინდა თეთრი პური"
    assert user_msgs[0]["audio_path"] == "/var/calls/call_001_turn1.wav"

    # Hang up call: ending session stops auto_phone from attaching a future call to the old ended one
    end_res = client.post(f"/agent/history/{sid}/end")
    assert end_res.status_code == 200
    p3 = client.post(
        "/agent/chat",
        json={
            "session_id": "auto_phone",
            "channel": "phone_call",
            "caller_phone": "+995555998877",
            "message": "გამარჯობა",
            "language": "ka",
        },
    )
    assert p3.status_code == 200
    assert p3.json()["session_id"] != sid
