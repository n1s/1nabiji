from __future__ import annotations

import pathlib
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_monolith_app
from solana_rail import router as solana_router
from solana_rail.service import SolanaFamilyWalletService
from solana_rail.spl import TOKEN_PROGRAM_ID, derive_associated_token_address, spl_approve, spl_revoke
from solana_rail.wallets import FamilyOwnerWallet, PaymentDelegateKeyStore, assert_no_owner_key_overlap


def test_key_separation_payment_never_holds_child_owner_key(tmp_path: Path) -> None:
    fam_dir = tmp_path / "keys_family"
    del_dir = tmp_path / "keys_delegate"
    fam = FamilyOwnerWallet(fam_dir)
    delegate_ks = PaymentDelegateKeyStore(del_dir, child_owner_pubkey=fam.owner_address)

    assert assert_no_owner_key_overlap(fam, delegate_ks) is True
    assert delegate_ks.has_owner_private_key is False
    assert delegate_ks.delegate_address != fam.owner_address

    # Ensure payment/ package never imports FamilyOwnerWallet
    for py_file in pathlib.Path("payment").rglob("*.py"):
        if "tests" in py_file.parts:
            continue
        txt = py_file.read_text(encoding="utf-8")
        assert "FamilyOwnerWallet" not in txt
        assert "keys_family" not in txt


def test_spl_approve_and_revoke_instructions_valid() -> None:
    from solders.keypair import Keypair

    owner = Keypair()
    delegate = Keypair()
    mint = Keypair().pubkey()
    ata = derive_associated_token_address(owner.pubkey(), mint)

    ix_app = spl_approve(ata, delegate.pubkey(), owner.pubkey(), 15_000_000)
    assert ix_app.program_id == TOKEN_PROGRAM_ID
    assert ix_app.data[0] == 4

    ix_rev = spl_revoke(ata, owner.pubkey())
    assert ix_rev.program_id == TOKEN_PROGRAM_ID
    assert ix_rev.data == bytes([5])


def test_solana_stage9_bootstrap_approve_revoke_and_guard_freeze(tmp_path: Path) -> None:
    isolated_service = SolanaFamilyWalletService(
        family_keys_dir=tmp_path / "fam",
        delegate_keys_dir=tmp_path / "del",
        escrow_keys_dir=tmp_path / "esc",
        state_path=tmp_path / "state.json",
        mode="sim",
    )
    orig_service = solana_router.service
    solana_router.service = isolated_service
    try:
        app = create_monolith_app()
        client = TestClient(app)

        # /approve UI contains Solana wallet widget + Emergency Freeze button
        approve_html = client.get("/approve").text
        assert "Emergency Freeze (SPL Revoke)" in approve_html
        assert "Sign SPL Approve" in approve_html
        assert "solana_x402_escrow" in approve_html

        # 1. Health & key isolation
        h = client.get("/solana/health")
        assert h.status_code == 200
        hd = h.json()
        assert hd["key_separation"]["payment_has_owner_key"] is False
        assert hd["key_separation"]["owner_delegate_distinct"] is True

        # 2. Daughter replenishes 50 USDC
        b = client.post("/solana/devnet/bootstrap", json={"amount_usdc": 50.0})
        assert b.status_code == 200
        bd = b.json()
        assert bd["wallet"]["usdc_balance"] == 50.0
        assert bd["wallet"]["gel_equivalent"] > 50.0  # converted by NBG FX
        assert bd["wallet"]["frozen"] is True

        # 3. Daughter signs SPL Approve for 15 USDC
        ap = client.post("/solana/wallet/approve", json={"amount_usdc": 15.0})
        assert ap.status_code == 200
        apd = ap.json()
        assert apd["wallet"]["delegate_active"] is True
        assert apd["wallet"]["delegated_allowance_usdc"] == 15.0
        assert apd["wallet"]["frozen"] is False

        # Delegate check passes for 8 USDC, fails for 20 USDC
        c_ok = client.get("/solana/delegate/check?required_usdc=8.0").json()
        assert c_ok["allowed"] is True
        c_over = client.get("/solana/delegate/check?required_usdc=20.0").json()
        assert c_over["allowed"] is False

        # 4. Create Solana mandate + cart and verify Guard allows while delegate active
        m_resp = client.post(
            "/guard/mandates",
            json={
                "payment_rail": "solana_x402_escrow",
                "daily_limit_gel": 60.0,
                "per_order_auto_limit_gel": 40.0,
                # A fresh budget for this scenario: the family mandate now keeps
                # its daily counters, which is the point of a daily limit.
                "replace": True,
            },
        )
        assert m_resp.status_code == 200
        mandate_id = m_resp.json()["mandate_id"]

        # Pick a deterministic product from /api/store/search (cached/merged catalog)
        from merchant import main as merchant_main
        from merchant.models import LocalizedText, ProductItem, VenueInfo

        v_slug = "carrefour-isani"
        if v_slug not in merchant_main.cache._data.get("venues", {}):
            merchant_main.cache._data["venues"][v_slug] = VenueInfo(
                venue_id="v_carrefour_test",
                slug=v_slug,
                name="Carrefour Isani",
                merchant_id="carrefour_ge",
                delivery_fee_tetri=0,
                rating=4.8,
            ).model_dump()
        merchant_main.cache._data["items"]["sol_test_milk"] = ProductItem(
            item_id="sol_test_milk",
            name=LocalizedText(en="Milk 1L", ka="რძე 1ლ"),
            description=LocalizedText(en="Fresh milk", ka="ახალი რძე"),
            price_tetri=500,
            price_gel=5.00,
            venue_id="v_carrefour_test",
            venue_slug=v_slug,
            venue_name="Carrefour Isani",
            merchant_id="carrefour_ge",
            category="grocery",
            in_stock=True,
        ).model_dump()

        cart_resp = client.post(
            "/ucp/carts",
            json={
                "venue_slug": v_slug,
                "items": [{"item_id": "sol_test_milk", "qty": 1}],
                "delivery_address": "Tbilisi, Rustaveli Ave 12",
            },
        )
        assert cart_resp.status_code == 200
        cm = cart_resp.json()["cart_mandate"]
        vp_resp = client.post(
            "/guard/voice-intent/sign",
            json={"cart_id": cm["cart_id"], "cart_hash": cm["cart_hash"], "confirmed_text": "დიახ"},
        )
        assert vp_resp.status_code == 200
        vp = vp_resp.json()

        auth_resp = client.post(
            "/guard/authorize/payment",
            json={"mandate_id": mandate_id, "cart_id": cm["cart_id"], "voice_intent": vp},
        )
        assert auth_resp.status_code == 200
        auth_ok = auth_resp.json()
        assert auth_ok["decision"] == "APPROVED"
        assert auth_ok["payment_token"]["payment_rail"] == "solana_x402_escrow"

        # 5. Daughter clicks Emergency Freeze (SPL Revoke)
        rv = client.post("/solana/wallet/revoke")
        assert rv.status_code == 200
        rvd = rv.json()
        assert rvd["frozen"] is True
        assert rvd["wallet"]["delegate_active"] is False
        assert rvd["wallet"]["delegated_allowance_usdc"] == 0.0

        # 6. Guard immediately blocks next Solana order after Emergency Freeze
        auth_frozen = client.post(
            "/guard/authorize/payment",
            json={"mandate_id": mandate_id, "cart_id": cm["cart_id"], "voice_intent": vp},
        ).json()
        assert auth_frozen["decision"] == "BLOCKED"
        assert "solana_emergency_freeze_revoked" in auth_frozen["blocked_rules"]
    finally:
        solana_router.service = orig_service
