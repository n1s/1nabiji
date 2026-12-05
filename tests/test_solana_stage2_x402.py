from __future__ import annotations

import base64
import pathlib
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_monolith_app
from guard import main as guard_main
from merchant import main as merchant_main
from merchant.models import LocalizedText, ProductItem, VenueInfo
from payment import main as payment_main
from payment.storage import PaymentDatabase
from solana_rail import router as solana_router
from solana_rail.config import CAIP2_SOLANA_DEVNET
from solana_rail.service import SolanaFamilyWalletService
from solana_rail.spl import derive_associated_token_address
from solana_rail.x402 import (
    X402OnChainVerifier,
    build_memo_text,
    decode_x402_header,
    encode_x402_header,
)


def _seed_test_product() -> tuple[str, str]:
    v_slug = "carrefour-x402-test"
    merchant_main.cache._data.setdefault("venues", {})
    merchant_main.cache._data.setdefault("items", {})
    merchant_main.cache._data["venues"][v_slug] = VenueInfo(
        venue_id="v_carrefour_x402",
        slug=v_slug,
        name="Carrefour Vazisubani",
        merchant_id="carrefour_ge",
        delivery_fee_tetri=0,
        rating=4.9,
    ).model_dump()
    merchant_main.cache._data["items"]["x402_milk"] = ProductItem(
        item_id="x402_milk",
        name=LocalizedText(en="Milk 1L", ka="რძე 1ლ"),
        description=LocalizedText(en="Fresh milk", ka="ახალი რძე"),
        price_tetri=520,
        price_gel=5.20,
        venue_id="v_carrefour_x402",
        venue_slug=v_slug,
        venue_name="Carrefour Vazisubani",
        merchant_id="carrefour_ge",
        category="grocery",
        in_stock=True,
    ).model_dump()
    merchant_main.cache._data["items"]["x402_bread"] = ProductItem(
        item_id="x402_bread",
        name=LocalizedText(en="White Bread", ka="თეთრი პური"),
        description=LocalizedText(en="Sliced white bread", ka="დაჭრილი პური"),
        price_tetri=140,
        price_gel=1.40,
        venue_id="v_carrefour_x402",
        venue_slug=v_slug,
        venue_name="Carrefour Vazisubani",
        merchant_id="carrefour_ge",
        category="bakery",
        in_stock=True,
    ).model_dump()
    return v_slug, "x402_milk"


def _make_isolated_env(tmp_path: Path):
    isolated_sol = SolanaFamilyWalletService(
        family_keys_dir=tmp_path / "fam",
        delegate_keys_dir=tmp_path / "del",
        escrow_keys_dir=tmp_path / "esc",
        state_path=tmp_path / "state.json",
        mode="sim",
    )
    from agent import main as agent_main
    from agent.storage import AgentHistoryDatabase
    from guard.audit_log import GuardDatabase
    from guard.fx_feed import NBGFeedService

    orig_sol = solana_router.service
    orig_pay_db = payment_main.service.db
    orig_pay_del = payment_main.service.solana_delegate
    orig_pay_ref = payment_main.service.solana_refund_executor
    orig_esc_prov = merchant_main.ucp_service.escrow_target_provider
    orig_verifier = merchant_main.ucp_service.x402_verifier
    orig_guard_db = guard_main.firewall.db
    orig_guard_fx = guard_main.firewall.fx
    orig_agent_db = agent_main.planner.db
    orig_agent_sessions = agent_main.planner.sessions

    test_guard_db = GuardDatabase(tmp_path / "guard_x402_test.db")
    solana_router.service = isolated_sol
    payment_main.service.db = PaymentDatabase(tmp_path / "payment_x402_test.db", "rec_test")
    merchant_main.ucp_service.x402_verifier = X402OnChainVerifier(rpc=isolated_sol.rpc)
    guard_main.firewall.db = test_guard_db
    guard_main.firewall.fx = NBGFeedService(test_guard_db)
    agent_main.planner.db = AgentHistoryDatabase(tmp_path / "agent_x402_test.db")
    agent_main.planner.sessions = {}
    app = create_monolith_app()
    client = TestClient(app)

    def cleanup() -> None:
        solana_router.service = orig_sol
        payment_main.service.db = orig_pay_db
        payment_main.service.solana_delegate = orig_pay_del
        payment_main.service.solana_refund_executor = orig_pay_ref
        merchant_main.ucp_service.escrow_target_provider = orig_esc_prov
        merchant_main.ucp_service.x402_verifier = orig_verifier
        guard_main.firewall.db = orig_guard_db
        guard_main.firewall.fx = orig_guard_fx
        agent_main.planner.db = orig_agent_db
        agent_main.planner.sessions = orig_agent_sessions

    return isolated_sol, client, cleanup


def test_x402_v2_checkout_402_challenge_200_settle_refund_and_freeze(tmp_path: Path) -> None:
    isolated_sol, client, cleanup = _make_isolated_env(tmp_path)
    try:
        v_slug, item_id = _seed_test_product()

        # UI sanity: /chat and /approve carry Solana x402 controls & Explorer blocks
        chat_html = client.get("/chat").text
        assert "solana_x402_escrow" in chat_html
        assert "x402TraceBox" in chat_html
        assert "createQuickSolanaMandate" in chat_html

        approve_html = client.get("/approve").text
        assert "solEscrowUsdc" in approve_html
        assert "paySolSummary" in approve_html

        # 1. Daughter replenishes 50 USDC & signs SPL Approve for 20 USDC
        b = client.post("/solana/devnet/bootstrap", json={"amount_usdc": 50.0})
        assert b.status_code == 200
        ap = client.post("/solana/wallet/approve", json={"amount_usdc": 20.0})
        assert ap.status_code == 200
        st_before = client.get("/solana/wallet/status").json()
        assert st_before["usdc_balance"] == pytest.approx(50.0, abs=1e-4)
        assert st_before["delegated_allowance_usdc"] == pytest.approx(20.0, abs=1e-4)
        assert st_before["escrow_usdc_balance"] == pytest.approx(0.0, abs=1e-4)

        # 2. Direct Merchant x402 probe without PAYMENT-SIGNATURE -> HTTP 402 + PAYMENT-REQUIRED
        cart_resp = client.post(
            "/ucp/carts",
            json={
                "venue_slug": v_slug,
                "items": [{"item_id": item_id, "qty": 1}],
                "delivery_address": "Tbilisi, Rustaveli Ave 12",
            },
        )
        assert cart_resp.status_code == 200
        cm = cart_resp.json()["cart_mandate"]

        probe = client.post(
            "/ucp/checkout",
            json={
                "cart_id": cm["cart_id"],
                "cart_hash": cm["cart_hash"],
                "payment_rail": "solana_x402_escrow",
                "payment_token": "tok_probe_1",
                "idempotency_key": f"probe_{uuid.uuid4().hex[:8]}",
                "expected_usdc": 2.0,
                "gel_per_usd": 2.60,
            },
        )
        assert probe.status_code == 402
        assert "payment-required" in {k.lower(): v for k, v in probe.headers.items()}
        pr = decode_x402_header(probe.headers["PAYMENT-REQUIRED"])
        assert pr["x402Version"] == 2
        assert pr["network"] == CAIP2_SOLANA_DEVNET
        assert pr["asset"] == st_before["usdc_mint"]
        assert pr["payTo"] == st_before["escrow_usdc_ata"]
        assert pr["amount"] == "2000000"
        assert pr["cartHash"] == cm["cart_hash"]

        # 3. Full E2E via /policy/evaluate-and-execute (Guard -> HTTP 402 -> Delegate TX -> 5-Step Verify -> HTTP 200)
        mandate = client.post(
            "/guard/mandates",
            json={
                "payment_rail": "solana_x402_escrow",
                "daily_limit_gel": 60.0,
                "per_order_auto_limit_gel": 40.0,
                "auto_refund_limit_gel": 25.0,
            },
        ).json()
        vp = client.post(
            "/guard/voice-intent/sign",
            json={"cart_id": cm["cart_id"], "cart_hash": cm["cart_hash"], "confirmed_text": "დიახ"},
        ).json()

        pol = client.post(
            "/policy/evaluate-and-execute",
            json={
                "mandate_id": mandate["mandate_id"],
                "cart_id": cm["cart_id"],
                "transcript": "მინდა რძე",
                "voice_intent": vp,
                "idempotency_key": f"sol_e2e_{uuid.uuid4().hex[:8]}",
                "sync_merchant_checkout": True,
            },
        )
        assert pol.status_code == 200
        pd = pol.json()
        assert pd["decision"] == "APPROVED"
        pay = pd["payment"]
        assert pay["status"] == "Succeeded"
        assert pay["payment_rail"] == "solana_x402_escrow"
        assert pay["amount_gel"] == pytest.approx(5.20, abs=0.01)
        assert pay["amount_usdc"] > 0.0
        assert pay["solana_tx_sig"]
        assert len(pay["x402_trace"]) == 4
        assert [s["step"] for s in pay["x402_trace"]] == [
            "guard_ed25519_token",
            "merchant_http_402",
            "solana_transfer_checked_memo",
            "merchant_5step_rpc_verify",
        ]
        assert all(s["ok"] is True for s in pay["x402_trace"])
        mc = pay["merchant_checkout"]
        assert mc["payment_rail"] == "solana_x402_escrow"
        assert len(mc["x402_verified_steps"]) == 5

        st_after_pay = client.get("/solana/wallet/status").json()
        paid_usdc = pay["amount_usdc"]
        assert st_after_pay["usdc_balance"] == pytest.approx(50.0 - paid_usdc, abs=1e-4)
        assert st_after_pay["delegated_allowance_usdc"] == pytest.approx(20.0 - paid_usdc, abs=1e-4)
        assert st_after_pay["escrow_usdc_balance"] == pytest.approx(paid_usdc, abs=1e-4)

        # 4. Solana Escrow Refund (Escrow Vault ATA -> Daughter ATA + SPL Memo)
        ref = client.post(
            "/policy/evaluate-and-execute-refund",
            json={
                "mandate_id": mandate["mandate_id"],
                "order_id": pay["order_id"],
                "pay_id": pay["pay_id"],
                "requested_refund_gel": 2.60,
                "defect_reason": "Damaged milk carton",
                "photo_sha256": uuid.uuid4().hex + uuid.uuid4().hex,
                "execute_refund": True,
            },
        )
        assert ref.status_code == 200
        rd = ref.json()
        assert rd["decision"] == "APPROVED"
        rf = rd["refund"]
        assert rf["status"] == "PartialReturned"
        assert rf["refunded_gel"] == pytest.approx(2.60, abs=0.01)
        assert rf["refunded_usdc"] > 0.0
        assert rf["solana_tx_sig"]

        st_after_ref = client.get("/solana/wallet/status").json()
        assert st_after_ref["usdc_balance"] == pytest.approx(
            st_after_pay["usdc_balance"] + rf["refunded_usdc"], abs=1e-4
        )
        assert st_after_ref["escrow_usdc_balance"] == pytest.approx(
            paid_usdc - rf["refunded_usdc"], abs=1e-4
        )

        # 5. /agent/chat E2E with preferred_rail="solana_x402_escrow"
        c1 = client.post(
            "/agent/chat",
            json={
                "session_id": "x402_chat_1",
                "message": "მინდა პური",
                "preferred_rail": "solana_x402_escrow",
            },
        )
        assert c1.status_code == 200
        assert c1.json()["awaiting_confirmation"] is True

        c2 = client.post(
            "/agent/chat",
            json={
                "session_id": "x402_chat_1",
                "message": "დიახ",
                "preferred_rail": "solana_x402_escrow",
                "confirm_intent": True,
            },
        )
        assert c2.status_code == 200
        c2d = c2.json()
        assert c2d["policy_decision"] == "APPROVED", (
            f"decision={c2d.get('policy_decision')} reason={c2d.get('reason')} reply={c2d.get('reply_en')} basket={c2d.get('basket')}"
        )
        assert c2d["payment_rail"] == "solana_x402_escrow"
        assert c2d["solana_tx_sig"]
        assert len(c2d["x402_trace"]) == 4

        # 6. Emergency Freeze blocks subsequent Solana purchase with zero USDC deducted
        bal_before_freeze = client.get("/solana/wallet/status").json()["usdc_balance"]
        assert client.post("/solana/wallet/revoke").status_code == 200

        c3 = client.post(
            "/agent/chat",
            json={
                "session_id": "x402_chat_frozen",
                "message": "მინდა რძე",
                "preferred_rail": "solana_x402_escrow",
                "confirm_intent": True,
            },
        )
        assert c3.status_code == 200
        c3d = c3.json()
        assert c3d["policy_decision"] == "BLOCKED"
        assert client.get("/solana/wallet/status").json()["usdc_balance"] == pytest.approx(
            bal_before_freeze, abs=1e-5
        )
    finally:
        cleanup()


def test_x402_5step_verifier_rejects_replay_fake_mint_wrong_ata_underpay_and_bad_memo(
    tmp_path: Path,
) -> None:
    import asyncio
    from solders.keypair import Keypair

    async def _run() -> None:
        isolated_sol, client, cleanup = _make_isolated_env(tmp_path)
        try:
            v_slug, item_id = _seed_test_product()
            assert client.post("/solana/devnet/bootstrap", json={"amount_usdc": 50.0}).status_code == 200
            assert client.post("/solana/wallet/approve", json={"amount_usdc": 20.0}).status_code == 200

            cart_resp = client.post(
                "/ucp/carts",
                json={"venue_slug": v_slug, "items": [{"item_id": item_id, "qty": 1}]},
            )
            cm = cart_resp.json()["cart_mandate"]
            idem = f"sec_{uuid.uuid4().hex[:8]}"

            # Step 1: get HTTP 402 requirements
            probe = client.post(
                "/ucp/checkout",
                json={
                    "cart_id": cm["cart_id"],
                    "cart_hash": cm["cart_hash"],
                    "payment_rail": "solana_x402_escrow",
                    "payment_token": "tok_sec_1",
                    "idempotency_key": idem,
                    "expected_usdc": 2.0,
                    "gel_per_usd": 2.60,
                },
            )
            assert probe.status_code == 402
            pr = decode_x402_header(probe.headers["PAYMENT-REQUIRED"])
            order_id = pr["orderId"]
            real_mint = pr["asset"]
            real_escrow_ata = pr["payTo"]
            real_escrow_owner = pr["escrowOwner"]

            del_view = isolated_sol.delegate_view()

            # Execute real simulated delegate transfer for wrong memo first -> rejected by Step 5
            bad_memo_tx = await del_view.execute_delegated_x402_payment(
                usdc_mint=real_mint,
                escrow_owner_pubkey=real_escrow_owner,
                pay_to_escrow_ata=real_escrow_ata,
                amount_usdc=2.0,
                order_id="wrong_order",
                cart_hash="wrong_hash",
                latest_audit_hash="genesis",
            )
            bad_memo_hdr = encode_x402_header(
                {"tx_sig": bad_memo_tx["tx_sig"], "tx_b64": bad_memo_tx["tx_b64"], "on_chain": False}
            )
            r_bad_memo = client.post(
                "/ucp/checkout",
                headers={"PAYMENT-SIGNATURE": bad_memo_hdr},
                json={
                    "cart_id": cm["cart_id"],
                    "cart_hash": cm["cart_hash"],
                    "payment_rail": "solana_x402_escrow",
                    "payment_token": "tok_sec_1",
                    "idempotency_key": idem,
                    "expected_usdc": 2.0,
                    "gel_per_usd": 2.60,
                },
            )
            assert r_bad_memo.status_code == 402
            assert "x402_memo_mismatch" in r_bad_memo.json()["detail"]

            # Test Step 3 (Fake Mint) directly on verifier
            fake_mint = str(Keypair().pubkey())
            fake_mint_tx = await del_view.execute_delegated_x402_payment(
                usdc_mint=fake_mint,
                escrow_owner_pubkey=real_escrow_owner,
                pay_to_escrow_ata=str(derive_associated_token_address(Keypair().pubkey(), Keypair().pubkey())),
                amount_usdc=2.0,
                order_id=order_id,
                cart_hash=cm["cart_hash"],
                latest_audit_hash="abc",
            )
            with pytest.raises(ValueError, match="x402_fake_mint_mismatch"):
                await merchant_main.ucp_service.x402_verifier.verify_payment_signature(
                    payment_signature_header=encode_x402_header(
                        {"tx_sig": fake_mint_tx["tx_sig"], "tx_b64": fake_mint_tx["tx_b64"], "on_chain": False}
                    ),
                    expected_order_id=order_id,
                    expected_cart_hash=cm["cart_hash"],
                    expected_mint=real_mint,
                    expected_escrow_ata=real_escrow_ata,
                    required_amount_raw=2_000_000,
                )

            # Test Step 4 (Wrong Escrow ATA)
            wrong_ata_tx = await del_view.execute_delegated_x402_payment(
                usdc_mint=real_mint,
                escrow_owner_pubkey=real_escrow_owner,
                pay_to_escrow_ata=str(Keypair().pubkey()),
                amount_usdc=2.0,
                order_id=order_id,
                cart_hash=cm["cart_hash"],
                latest_audit_hash="abc",
            )
            with pytest.raises(ValueError, match="x402_wrong_escrow_ata"):
                await merchant_main.ucp_service.x402_verifier.verify_payment_signature(
                    payment_signature_header=encode_x402_header(
                        {"tx_sig": wrong_ata_tx["tx_sig"], "tx_b64": wrong_ata_tx["tx_b64"], "on_chain": False}
                    ),
                    expected_order_id=order_id,
                    expected_cart_hash=cm["cart_hash"],
                    expected_mint=real_mint,
                    expected_escrow_ata=real_escrow_ata,
                    required_amount_raw=2_000_000,
                )

            # Test Step 4 (Underpayment)
            under_tx = await del_view.execute_delegated_x402_payment(
                usdc_mint=real_mint,
                escrow_owner_pubkey=real_escrow_owner,
                pay_to_escrow_ata=real_escrow_ata,
                amount_usdc=0.5,
                order_id=order_id,
                cart_hash=cm["cart_hash"],
                latest_audit_hash="abc",
            )
            with pytest.raises(ValueError, match="x402_insufficient_amount"):
                await merchant_main.ucp_service.x402_verifier.verify_payment_signature(
                    payment_signature_header=encode_x402_header(
                        {"tx_sig": under_tx["tx_sig"], "tx_b64": under_tx["tx_b64"], "on_chain": False}
                    ),
                    expected_order_id=order_id,
                    expected_cart_hash=cm["cart_hash"],
                    expected_mint=real_mint,
                    expected_escrow_ata=real_escrow_ata,
                    required_amount_raw=2_000_000,
                )

            # Valid checkout -> Step 1 Replay Attack check on second cart using same tx_sig!
            good_tx = await del_view.execute_delegated_x402_payment(
                usdc_mint=real_mint,
                escrow_owner_pubkey=real_escrow_owner,
                pay_to_escrow_ata=real_escrow_ata,
                amount_usdc=2.0,
                order_id=order_id,
                cart_hash=cm["cart_hash"],
                latest_audit_hash="abc",
            )
            good_hdr = encode_x402_header(
                {"tx_sig": good_tx["tx_sig"], "tx_b64": good_tx["tx_b64"], "on_chain": False}
            )
            ok_resp = client.post(
                "/ucp/checkout",
                headers={"PAYMENT-SIGNATURE": good_hdr},
                json={
                    "cart_id": cm["cart_id"],
                    "cart_hash": cm["cart_hash"],
                    "payment_rail": "solana_x402_escrow",
                    "payment_token": "tok_sec_1",
                    "idempotency_key": idem,
                    "expected_usdc": 2.0,
                    "gel_per_usd": 2.60,
                },
            )
            assert ok_resp.status_code == 200
            assert "payment-response" in {k.lower(): v for k, v in ok_resp.headers.items()}

            # Replay exact same signature against a new order -> x402_replay_attack!
            idem2 = f"sec_rep_{uuid.uuid4().hex[:8]}"
            client.post(
                "/ucp/checkout",
                json={
                    "cart_id": cm["cart_id"],
                    "cart_hash": cm["cart_hash"],
                    "payment_rail": "solana_x402_escrow",
                    "payment_token": "tok_sec_2",
                    "idempotency_key": idem2,
                    "expected_usdc": 2.0,
                    "gel_per_usd": 2.60,
                },
            )
            replay = client.post(
                "/ucp/checkout",
                headers={"PAYMENT-SIGNATURE": good_hdr},
                json={
                    "cart_id": cm["cart_id"],
                    "cart_hash": cm["cart_hash"],
                    "payment_rail": "solana_x402_escrow",
                    "payment_token": "tok_sec_2",
                    "idempotency_key": idem2,
                    "expected_usdc": 2.0,
                    "gel_per_usd": 2.60,
                },
            )
            assert replay.status_code == 402
            assert "x402_replay_attack" in replay.json()["detail"]
        finally:
            cleanup()

    asyncio.run(_run())


def test_payment_never_references_solana_family_wallet_service() -> None:
    for py_file in pathlib.Path("payment").rglob("*.py"):
        if "tests" in py_file.parts:
            continue
        txt = py_file.read_text(encoding="utf-8")
        assert "FamilyOwnerWallet" not in txt
        assert "SolanaFamilyWalletService" not in txt
        assert "EscrowMultisigKeyStore" not in txt
