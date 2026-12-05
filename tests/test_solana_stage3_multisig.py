from __future__ import annotations

import pathlib
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_monolith_app
from merchant import main as merchant_main
from merchant.models import LocalizedText, ProductItem, VenueInfo
from payment import main as payment_main
from payment.storage import PaymentDatabase
from solana_rail import router as solana_router
from solana_rail.service import SolanaFamilyWalletService
from solana_rail.spl import (
    TOKEN_PROGRAM_ID,
    derive_associated_token_address,
    spl_initialize_multisig2,
    spl_transfer_checked,
)
from solana_rail.x402 import X402OnChainVerifier


def _seed_stage3_item() -> tuple[str, str]:
    v_slug = "carrefour-stage3-ms"
    merchant_main.cache._data.setdefault("venues", {})
    merchant_main.cache._data.setdefault("items", {})
    merchant_main.cache._data["venues"][v_slug] = VenueInfo(
        venue_id="v_car_s3",
        slug=v_slug,
        name="Carrefour Stage3 Multisig",
        merchant_id="carrefour_ge",
        delivery_fee_tetri=0,
        rating=4.9,
    ).model_dump()
    merchant_main.cache._data["items"]["ms_cheese"] = ProductItem(
        item_id="ms_cheese",
        name=LocalizedText(en="Sulguni Cheese", ka="სულგუნი"),
        description=LocalizedText(en="Fresh Georgian cheese", ka="ახალი სულგუნი"),
        price_tetri=1040,
        price_gel=10.40,
        venue_id="v_car_s3",
        venue_slug=v_slug,
        venue_name="Carrefour Stage3 Multisig",
        merchant_id="carrefour_ge",
        category="grocery",
        in_stock=True,
    ).model_dump()
    return v_slug, "ms_cheese"


def _make_stage3_env(tmp_path: Path):
    isolated_sol = SolanaFamilyWalletService(
        family_keys_dir=tmp_path / "fam",
        delegate_keys_dir=tmp_path / "del",
        escrow_keys_dir=tmp_path / "esc",
        state_path=tmp_path / "state.json",
        mode="sim",
    )
    from agent import main as agent_main
    from agent.storage import AgentHistoryDatabase
    from guard import main as guard_main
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

    test_guard_db = GuardDatabase(tmp_path / "guard_ms_test.db")
    solana_router.service = isolated_sol
    payment_main.service.db = PaymentDatabase(tmp_path / "payment_ms_test.db", "rec_ms_test")
    merchant_main.ucp_service.x402_verifier = X402OnChainVerifier(rpc=isolated_sol.rpc)
    guard_main.firewall.db = test_guard_db
    guard_main.firewall.fx = NBGFeedService(test_guard_db)
    agent_main.planner.db = AgentHistoryDatabase(tmp_path / "agent_ms_test.db")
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


def test_spl_initialize_multisig2_instruction_and_transfer_checked(tmp_path: Path) -> None:
    svc = SolanaFamilyWalletService(
        family_keys_dir=tmp_path / "fam",
        delegate_keys_dir=tmp_path / "del",
        escrow_keys_dir=tmp_path / "esc",
        state_path=tmp_path / "state.json",
        mode="sim",
    )
    ms_pk = svc.escrow_keys.multisig_pubkey
    signers = svc.escrow_keys.signer_pubkeys(svc.family_wallet.owner_pubkey)
    assert len({str(p) for p in signers}) == 3

    ix_init = spl_initialize_multisig2(multisig=ms_pk, signers=signers, m=2)
    assert ix_init.program_id == TOKEN_PROGRAM_ID
    assert bytes(ix_init.data) == bytes([19, 2])
    assert ix_init.accounts[0].pubkey == ms_pk
    assert ix_init.accounts[0].is_writable is True
    assert [a.pubkey for a in ix_init.accounts[1:]] == signers

    mint_pk = svc.escrow_keys.escrow_vault_keypair.pubkey()
    src_ata = derive_associated_token_address(ms_pk, mint_pk)
    dst_ata = derive_associated_token_address(svc.escrow_keys.merchant_keypair.pubkey(), mint_pk)
    ix_xfer = spl_transfer_checked(
        source_ata=src_ata,
        mint=mint_pk,
        dest_ata=dst_ata,
        authority=ms_pk,
        amount_base_units=1_000_000,
        decimals=6,
        multisig_signers=[
            svc.escrow_keys.guard_keypair.pubkey(),
            svc.escrow_keys.merchant_keypair.pubkey(),
        ],
    )
    assert ix_xfer.accounts[3].pubkey == ms_pk
    assert ix_xfer.accounts[3].is_signer is False
    assert ix_xfer.accounts[4].is_signer is True
    assert ix_xfer.accounts[5].is_signer is True


def test_stage3_2of3_multisig_escrow_release_dispute_and_1of3_blocked(tmp_path: Path) -> None:
    isolated_sol, client, cleanup = _make_stage3_env(tmp_path)
    try:
        v_slug, item_id = _seed_stage3_item()

        # /approve UI includes 2-of-3 Multisig controls
        approve_html = client.get("/approve").text
        assert "solInitMultisig" in approve_html
        assert "solMultisigRelease" in approve_html
        assert "solMultisigRefund" in approve_html
        assert "solMerchUsdc" in approve_html

        # 1. Bootstrap + Explicit Multisig Init (idempotent) + Approve 30 USDC
        assert client.post("/solana/devnet/bootstrap", json={"amount_usdc": 60.0}).status_code == 200
        ms_init = client.post("/solana/escrow/multisig/init")
        assert ms_init.status_code == 200
        assert ms_init.json()["threshold"] == "2-of-3"
        assert len(ms_init.json()["signers"]) == 3

        assert client.post("/solana/wallet/approve", json={"amount_usdc": 30.0}).status_code == 200
        st0 = client.get("/solana/wallet/status").json()
        assert st0["escrow_mode"] == "spl_multisig_2of3"
        assert st0["escrow_multisig_initialized"] is True
        assert st0["escrow_multisig_threshold"] == "2-of-3"
        assert st0["escrow_owner_pubkey"] == st0["escrow_multisig_pubkey"]
        assert st0["merchant_usdc_balance"] == pytest.approx(0.0, abs=1e-6)

        # 2. x402 Checkout settles USDC into 2-of-3 Multisig Escrow ATA
        mandate = client.post(
            "/guard/mandates",
            json={
                "payment_rail": "solana_x402_escrow",
                "daily_limit_gel": 80.0,
                "per_order_auto_limit_gel": 40.0,
                "auto_refund_limit_gel": 25.0,
            },
        ).json()
        cart_cm = client.post(
            "/ucp/carts",
            json={
                "venue_slug": v_slug,
                "items": [{"item_id": item_id, "qty": 1}],
                "delivery_address": "Tbilisi, Rustaveli Ave 12",
            },
        ).json()["cart_mandate"]
        vp = client.post(
            "/guard/voice-intent/sign",
            json={"cart_id": cart_cm["cart_id"], "cart_hash": cart_cm["cart_hash"], "confirmed_text": "დიახ"},
        ).json()
        pol = client.post(
            "/policy/evaluate-and-execute",
            json={
                "mandate_id": mandate["mandate_id"],
                "cart_id": cart_cm["cart_id"],
                "transcript": "მინდა სულგუნი",
                "voice_intent": vp,
                "idempotency_key": f"s3_pay_{uuid.uuid4().hex[:8]}",
                "sync_merchant_checkout": True,
            },
        ).json()
        assert pol["decision"] == "APPROVED"
        pay = pol["payment"]
        assert pay["status"] == "Succeeded"
        paid_usdc = pay["amount_usdc"]
        assert paid_usdc >= 3.0

        st1 = client.get("/solana/wallet/status").json()
        assert st1["escrow_usdc_balance"] == pytest.approx(paid_usdc, abs=1e-4)

        # 3. Any 1-of-3 or duplicate-signer drain attempt MUST fail (HTTP 400)
        for bad_roles in (["merchant"], ["child"], ["guard"], ["guard", "guard"]):
            r_bad_rel = client.post(
                "/solana/escrow/release",
                json={"order_id": pay["order_id"], "amount_usdc": 1.0, "signer_roles": bad_roles},
            )
            assert r_bad_rel.status_code == 400
            assert "multisig_quorum_not_met" in r_bad_rel.json()["detail"]

            r_bad_ref = client.post(
                "/solana/escrow/dispute-refund",
                json={
                    "order_id": pay["order_id"],
                    "refund_id": "bad_1of3",
                    "amount_usdc": 1.0,
                    "signer_roles": bad_roles,
                },
            )
            assert r_bad_ref.status_code == 400
            assert "multisig_quorum_not_met" in r_bad_ref.json()["detail"]

        # 4. 2-of-3 Happy-Path Delivery Settlement (Guard + Merchant ONLY — Child does NOT sign!)
        release_amt = round(paid_usdc / 2.0, 4)
        rel_resp = client.post(
            "/solana/escrow/release",
            json={"order_id": pay["order_id"], "amount_usdc": release_amt},
        )
        assert rel_resp.status_code == 200
        rel = rel_resp.json()
        assert rel["ok"] is True
        assert rel["signers_used"] == ["guard", "merchant"]
        assert isolated_sol.family_wallet.owner_address not in rel["signer_pubkeys"]
        assert rel["released_usdc"] == pytest.approx(release_amt, abs=1e-4)

        st2 = client.get("/solana/wallet/status").json()
        assert st2["escrow_usdc_balance"] == pytest.approx(paid_usdc - release_amt, abs=1e-4)
        assert st2["merchant_usdc_balance"] == pytest.approx(release_amt, abs=1e-4)

        # 5. 2-of-3 Dispute Refund (Child + Guard ONLY — Merchant does NOT sign!)
        refund_amt = round(paid_usdc - release_amt, 4)
        ref_resp = client.post(
            "/solana/escrow/dispute-refund",
            json={
                "order_id": pay["order_id"],
                "refund_id": "dispute_s3_1",
                "amount_usdc": refund_amt,
            },
        )
        assert ref_resp.status_code == 200
        ref = ref_resp.json()
        assert ref["ok"] is True
        assert ref["signers_used"] == ["child", "guard"]
        assert str(isolated_sol.escrow_keys.merchant_keypair.pubkey()) not in ref["signer_pubkeys"]
        assert ref["refunded_usdc"] == pytest.approx(refund_amt, abs=1e-4)

        st3 = client.get("/solana/wallet/status").json()
        assert st3["escrow_usdc_balance"] == pytest.approx(0.0, abs=1e-4)
        assert st3["merchant_usdc_balance"] == pytest.approx(release_amt, abs=1e-4)
        assert st3["usdc_balance"] == pytest.approx(st1["usdc_balance"] + refund_amt, abs=1e-4)
    finally:
        cleanup()


def test_payment_never_references_multisig_or_owner_keys() -> None:
    root = pathlib.Path(__file__).resolve().parent.parent
    forbidden = ("FamilyOwnerWallet", "SolanaFamilyWalletService", "EscrowMultisigKeyStore", "keys_family", "keys_escrow")
    for py_file in (root / "payment").rglob("*.py"):
        if "tests" in py_file.parts:
            continue
        text = py_file.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"Forbidden key reference {token} in {py_file}"
