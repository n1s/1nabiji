from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.transaction import Transaction

from solana_rail.config import explorer_address_url, explorer_tx_url, settings
from solana_rail.delegate_view import PaymentDelegateView
from solana_rail.rpc import SolanaDevnetRPCClient, SolanaRPCError
from solana_rail.spl import (
    SPL_MINT_ACCOUNT_SIZE,
    SPL_MULTISIG_ACCOUNT_SIZE,
    TOKEN_PROGRAM_ID,
    create_associated_token_account_idempotent,
    derive_associated_token_address,
    spl_approve,
    spl_initialize_mint2,
    spl_initialize_multisig2,
    spl_memo,
    spl_mint_to,
    spl_revoke,
    spl_transfer_checked,
    system_create_account,
    system_transfer,
)
from solana_rail.wallets import (
    EscrowMultisigKeyStore,
    FamilyOwnerWallet,
    PaymentDelegateKeyStore,
    assert_no_owner_key_overlap,
    unique_signers,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


FXProvider = Callable[[], Awaitable[dict[str, Any]]]
AuditHook = Callable[[str, str, str, dict[str, Any]], None]


class SolanaFamilyWalletService:
    """Solana Stage 9/10 Service: Daughter USD/USDC Family Wallet, SPL Approve/Revoke & Escrow Refunds.

    Architecture:
    - Holds `FamilyOwnerWallet` ONLY inside this Family Cabinet boundary.
    - `PaymentDelegateView` & `Payment` receive ONLY `payment_delegate` pubkey/keypair, NEVER `child_owner`!
    - Executes real Solana Devnet SPL Token transactions when RPC/faucet is funded,
      with transparent fallback state if Devnet faucet rate-limits offline/hackathon Wi-Fi.
    """

    def __init__(
        self,
        *,
        family_keys_dir: Path | None = None,
        delegate_keys_dir: Path | None = None,
        escrow_keys_dir: Path | None = None,
        state_path: Path | None = None,
        rpc: SolanaDevnetRPCClient | None = None,
        mode: str | None = None,
        fx_provider: FXProvider | None = None,
        audit_hook: AuditHook | None = None,
    ) -> None:
        self.mode = (mode or settings.mode).lower()
        self.state_path = state_path or settings.state_path
        self.rpc = rpc or SolanaDevnetRPCClient(
            rpc_url=settings.rpc_url,
            fallback_url=settings.rpc_fallback_url,
            commitment=settings.commitment,
        )
        self.family_wallet = FamilyOwnerWallet(family_keys_dir or settings.family_keys_dir)
        self.delegate_store = PaymentDelegateKeyStore(
            delegate_keys_dir or settings.delegate_keys_dir,
            child_owner_pubkey=self.family_wallet.owner_address,
        )
        self.escrow_keys = EscrowMultisigKeyStore(escrow_keys_dir or settings.escrow_keys_dir)
        self.fx_provider = fx_provider
        self.audit_hook = audit_hook

        if not assert_no_owner_key_overlap(self.family_wallet, self.delegate_store):
            raise RuntimeError("CRITICAL: Owner and Delegate Solana keys must never overlap")

        self._ensure_initial_state()

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_state(self, state: dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def _ensure_initial_state(self) -> None:
        st = self._load_state()
        changed = False
        if st.get("child_owner_pubkey") != self.family_wallet.owner_address:
            st["child_owner_pubkey"] = self.family_wallet.owner_address
            changed = True
        if st.get("payment_delegate_pubkey") != self.delegate_store.delegate_address:
            st["payment_delegate_pubkey"] = self.delegate_store.delegate_address
            changed = True
        if st.get("escrow_owner_pubkey") != self.escrow_keys.multisig_address:
            st["escrow_owner_pubkey"] = self.escrow_keys.multisig_address
            changed = True
        if st.get("escrow_multisig_pubkey") != self.escrow_keys.multisig_address:
            st["escrow_multisig_pubkey"] = self.escrow_keys.multisig_address
            changed = True
        if settings.usdc_mint and not st.get("usdc_mint"):
            st["usdc_mint"] = settings.usdc_mint
            st["on_chain_mint_created"] = True
            changed = True
        if st.get("usdc_mint"):
            mint_pk = Pubkey.from_string(st["usdc_mint"])
            if not st.get("child_usdc_ata"):
                st["child_usdc_ata"] = str(
                    derive_associated_token_address(self.family_wallet.owner_pubkey, mint_pk)
                )
                changed = True
            expected_ms_ata = str(
                derive_associated_token_address(self.escrow_keys.multisig_pubkey, mint_pk)
            )
            prev_ata = st.get("escrow_usdc_ata")
            if prev_ata and prev_ata != expected_ms_ata and not st.get("legacy_escrow_usdc_ata"):
                st["legacy_escrow_usdc_ata"] = prev_ata
            if prev_ata != expected_ms_ata:
                st["escrow_usdc_ata"] = expected_ms_ata
                changed = True
            expected_merch_ata = str(
                derive_associated_token_address(self.escrow_keys.merchant_keypair.pubkey(), mint_pk)
            )
            if st.get("merchant_usdc_ata") != expected_merch_ata:
                st["merchant_usdc_ata"] = expected_merch_ata
                changed = True
        st.setdefault("history", [])
        st.setdefault("sim_usdc_balance", 0.0)
        st.setdefault("sim_delegated_allowance_usdc", 0.0)
        st.setdefault("sim_delegate_active", False)
        st.setdefault("sim_escrow_usdc_balance", 0.0)
        st.setdefault("sim_merchant_usdc_balance", 0.0)
        st.setdefault("sim_escrow_multisig_initialized", False)
        if changed or not self.state_path.exists():
            self._save_state(st)

    def _append_history(
        self,
        st: dict[str, Any],
        *,
        action: str,
        amount_usdc: float,
        tx_sig: str | None,
        on_chain: bool,
        confirm_ms: int | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        entry = {
            "event_id": f"sol_{uuid.uuid4().hex[:10]}",
            "action": action,
            "amount_usdc": round(float(amount_usdc), 6),
            "tx_sig": tx_sig,
            "on_chain": on_chain,
            "explorer_url": explorer_tx_url(tx_sig) if on_chain and tx_sig else None,
            "confirm_ms": confirm_ms,
            "note": note,
            "timestamp": _now_iso(),
        }
        hist = list(st.get("history") or [])
        hist.insert(0, entry)
        st["history"] = hist[:40]
        if tx_sig:
            st["last_tx_sig"] = tx_sig
            st["last_on_chain"] = on_chain
        return entry

    async def _get_fx(self) -> dict[str, Any]:
        if self.fx_provider is not None:
            try:
                return await self.fx_provider()
            except Exception:
                pass
        return {
            "quote_id": "fx_default",
            "gel_per_usd": 2.60,
            "usdc_per_gel": round(1.0 / 2.60, 6),
            "source": "nbg_fallback",
        }

    def delegate_view(self) -> PaymentDelegateView:
        return PaymentDelegateView(
            delegate_keys_dir=self.delegate_store.delegate_keys_dir,
            state_path=self.state_path,
            rpc=self.rpc,
            mode=self.mode,
        )

    async def health(self) -> dict[str, Any]:
        st = self._load_state()
        rpc_health = (
            await self.rpc.get_health()
            if self.mode != "sim"
            else {"ok": True, "status": "sim_mode", "rpc_url": "sim://devnet"}
        )
        return {
            "ok": True,
            "service": "solana_devnet_rail",
            "mode": self.mode,
            "cluster": "devnet",
            "caip2": "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1",
            "commitment": self.rpc.commitment,
            "rpc": rpc_health,
            "child_owner_pubkey": self.family_wallet.owner_address,
            "payment_delegate_pubkey": self.delegate_store.delegate_address,
            "escrow_mode": "spl_multisig_2of3",
            "escrow_owner_pubkey": st.get("escrow_owner_pubkey") or self.escrow_keys.multisig_address,
            "escrow_multisig_pubkey": self.escrow_keys.multisig_address,
            "escrow_usdc_ata": st.get("escrow_usdc_ata"),
            "merchant_usdc_ata": st.get("merchant_usdc_ata"),
            "escrow_signers": self.escrow_keys.public_addresses(self.family_wallet.owner_address),
            "usdc_mint": st.get("usdc_mint"),
            "child_usdc_ata": st.get("child_usdc_ata"),
            "key_separation": {
                "payment_has_owner_key": self.delegate_store.has_owner_private_key,
                "owner_delegate_distinct": assert_no_owner_key_overlap(
                    self.family_wallet, self.delegate_store
                ),
            },
        }

    async def get_wallet_status(self) -> dict[str, Any]:
        st = self._load_state()
        fx = await self._get_fx()
        gel_per_usd = float(fx.get("gel_per_usd") or 2.60)

        mint_str = st.get("usdc_mint")
        ata_str = st.get("child_usdc_ata")
        escrow_ata_str = st.get("escrow_usdc_ata")
        merchant_ata_str = st.get("merchant_usdc_ata")
        escrow_owner_str = st.get("escrow_owner_pubkey") or self.escrow_keys.multisig_address
        sol_balance = 0.0
        delegate_sol_balance = 0.0
        escrow_usdc_balance = float(st.get("sim_escrow_usdc_balance", 0.0))
        merchant_usdc_balance = float(st.get("sim_merchant_usdc_balance", 0.0))
        usdc_balance = float(st.get("sim_usdc_balance", 0.0))
        delegated_allowance = float(st.get("sim_delegated_allowance_usdc", 0.0))
        delegate_active = bool(st.get("sim_delegate_active", False)) and delegated_allowance > 0.0
        on_chain_synced = False
        multisig_initialized = bool(
            st.get("escrow_multisig_on_chain") or st.get("sim_escrow_multisig_initialized")
        )
        multisig_m = 2
        multisig_n = 3

        if self.mode != "sim":
            try:
                sol_balance = await self.rpc.get_balance_sol(self.family_wallet.owner_pubkey)
                delegate_sol_balance = await self.rpc.get_balance_sol(
                    self.delegate_store.delegate_pubkey
                )
                if st.get("on_chain_mint_created") and ata_str:
                    acct = await self.rpc.get_parsed_token_account(ata_str)
                    if acct.get("exists"):
                        usdc_balance = float(acct["ui_amount"])
                        is_our_del = acct.get("delegate") == self.delegate_store.delegate_address
                        delegated_allowance = (
                            float(acct["delegated_ui_amount"]) if is_our_del else 0.0
                        )
                        delegate_active = is_our_del and delegated_allowance > 0.0
                        on_chain_synced = True
                if st.get("on_chain_mint_created") and escrow_ata_str:
                    e_acct = await self.rpc.get_parsed_token_account(escrow_ata_str)
                    if e_acct.get("exists"):
                        escrow_usdc_balance = float(e_acct["ui_amount"])
                if st.get("on_chain_mint_created") and merchant_ata_str:
                    m_acct = await self.rpc.get_parsed_token_account(merchant_ata_str)
                    if m_acct.get("exists"):
                        merchant_usdc_balance = float(m_acct["ui_amount"])
                if st.get("escrow_multisig_on_chain"):
                    ms_info = await self.rpc.get_multisig_info(self.escrow_keys.multisig_pubkey)
                    if ms_info.get("is_initialized"):
                        multisig_initialized = True
                        multisig_m = int(ms_info.get("m") or 2)
                        multisig_n = int(ms_info.get("n") or 3)
            except Exception:
                pass

        frozen = not delegate_active
        last_sig = st.get("last_tx_sig")
        last_on_chain = bool(st.get("last_on_chain"))
        return {
            "cluster": "devnet",
            "mode": "devnet_live" if (self.mode != "sim" and on_chain_synced) else self.mode,
            "on_chain_synced": on_chain_synced,
            "child_owner_pubkey": self.family_wallet.owner_address,
            "child_usdc_ata": ata_str,
            "payment_delegate_pubkey": self.delegate_store.delegate_address,
            "escrow_mode": "spl_multisig_2of3",
            "escrow_owner_pubkey": escrow_owner_str,
            "escrow_multisig_pubkey": self.escrow_keys.multisig_address,
            "escrow_multisig_initialized": multisig_initialized,
            "escrow_multisig_threshold": f"{multisig_m}-of-{multisig_n}",
            "escrow_multisig_signers": self.escrow_keys.public_addresses(
                self.family_wallet.owner_address
            ),
            "escrow_usdc_ata": escrow_ata_str,
            "escrow_usdc_balance": round(escrow_usdc_balance, 4),
            "merchant_usdc_ata": merchant_ata_str,
            "merchant_usdc_balance": round(merchant_usdc_balance, 4),
            "usdc_mint": mint_str,
            "sol_balance": sol_balance,
            "delegate_sol_balance": delegate_sol_balance,
            "usdc_balance": round(usdc_balance, 4),
            "gel_equivalent": round(usdc_balance * gel_per_usd, 2),
            "delegated_allowance_usdc": round(delegated_allowance, 4),
            "delegated_allowance_gel": round(delegated_allowance * gel_per_usd, 2),
            "delegate_active": delegate_active,
            "frozen": frozen,
            "fx_quote": fx,
            "key_separation_enforced": assert_no_owner_key_overlap(
                self.family_wallet, self.delegate_store
            ),
            "payment_has_owner_private_key": self.delegate_store.has_owner_private_key,
            "owner_explorer_url": explorer_address_url(self.family_wallet.owner_address),
            "ata_explorer_url": explorer_address_url(ata_str),
            "escrow_explorer_url": explorer_address_url(escrow_ata_str),
            "escrow_multisig_explorer_url": explorer_address_url(self.escrow_keys.multisig_address),
            "merchant_explorer_url": explorer_address_url(merchant_ata_str),
            "last_tx_sig": last_sig,
            "last_explorer_url": explorer_tx_url(last_sig) if last_on_chain and last_sig else None,
            "history": st.get("history") or [],
        }

    async def _ensure_devnet_sol(self, target_sol: float = 0.08) -> tuple[bool, str | None]:
        bal = await self.rpc.get_balance_sol(self.family_wallet.owner_pubkey)
        if bal >= target_sol:
            return True, None
        for lamports in (1_000_000_000, 500_000_000):
            try:
                await self.rpc.request_airdrop(self.family_wallet.owner_pubkey, lamports)
                return True, None
            except SolanaRPCError as exc:
                msg = str(exc)
                if "429" not in msg and "airdrop" not in msg.lower():
                    return False, msg
        return False, "Devnet faucet rate-limited (429). Fund child_owner via https://faucet.solana.com/ or retry."

    async def _gas_topup_instructions(self, owner_pk: Pubkey) -> list[Any]:
        """Prepare tiny Devnet SOL gas transfers from child_owner -> delegate & guard/merchant."""
        ixs: list[Any] = []
        try:
            owner_sol = await self.rpc.get_balance_sol(owner_pk)
            if owner_sol <= 0.06:
                return ixs
            del_sol = await self.rpc.get_balance_sol(self.delegate_store.delegate_pubkey)
            if del_sol < 0.008:
                ixs.append(
                    system_transfer(
                        owner_pk,
                        self.delegate_store.delegate_pubkey,
                        20_000_000,  # 0.02 SOL
                    )
                )
            guard_sol = await self.rpc.get_balance_sol(self.escrow_keys.guard_keypair.pubkey())
            if guard_sol < 0.006:
                ixs.append(
                    system_transfer(
                        owner_pk,
                        self.escrow_keys.guard_keypair.pubkey(),
                        10_000_000,  # 0.01 SOL
                    )
                )
        except Exception:
            pass
        return ixs

    async def bootstrap_and_fund(self, amount_usdc: float = 50.0) -> dict[str, Any]:
        """Daughter in US replenishes Devnet USDC wallet (creates test USDC mint/ATA if needed)."""
        if amount_usdc <= 0:
            raise ValueError("amount_usdc must be positive")
        st = self._load_state()
        base_units = int(round(amount_usdc * (10 ** settings.usdc_decimals)))

        if self.mode != "sim":
            sol_ok, sol_err = await self._ensure_devnet_sol(0.05)
            if sol_ok:
                try:
                    owner = self.family_wallet.owner_keypair
                    mint_str = st.get("usdc_mint")
                    ixs = []
                    signers: list[Keypair] = [owner]

                    if not mint_str or not st.get("on_chain_mint_created"):
                        mint_kp = Keypair()
                        mint_pk = mint_kp.pubkey()
                        rent = await self.rpc.get_minimum_balance_for_rent_exemption(
                            SPL_MINT_ACCOUNT_SIZE
                        )
                        ixs.append(
                            system_create_account(
                                payer=owner.pubkey(),
                                new_account=mint_pk,
                                lamports=rent,
                                space=SPL_MINT_ACCOUNT_SIZE,
                                owner_program=TOKEN_PROGRAM_ID,
                            )
                        )
                        ixs.append(
                            spl_initialize_mint2(
                                mint=mint_pk,
                                decimals=settings.usdc_decimals,
                                mint_authority=owner.pubkey(),
                            )
                        )
                        signers.append(mint_kp)
                        mint_str = str(mint_pk)
                    else:
                        mint_pk = Pubkey.from_string(mint_str)

                    child_ata = derive_associated_token_address(owner.pubkey(), mint_pk)
                    escrow_ata = derive_associated_token_address(
                        self.escrow_keys.escrow_owner_pubkey, mint_pk
                    )
                    ixs.append(
                        create_associated_token_account_idempotent(
                            payer=owner.pubkey(),
                            owner=owner.pubkey(),
                            mint=mint_pk,
                        )
                    )
                    ixs.append(
                        create_associated_token_account_idempotent(
                            payer=owner.pubkey(),
                            owner=self.escrow_keys.escrow_owner_pubkey,
                            mint=mint_pk,
                        )
                    )
                    ixs.append(
                        spl_mint_to(
                            mint=mint_pk,
                            dest_ata=child_ata,
                            mint_authority=owner.pubkey(),
                            amount_base_units=base_units,
                        )
                    )
                    ixs.extend(await self._gas_topup_instructions(owner.pubkey()))

                    bh = await self.rpc.get_latest_blockhash()
                    tx = Transaction.new_signed_with_payer(ixs, owner.pubkey(), signers, bh)
                    tx_sig, confirm_ms = await self.rpc.send_and_confirm(bytes(tx))

                    st["usdc_mint"] = mint_str
                    st["child_usdc_ata"] = str(child_ata)
                    st["escrow_owner_pubkey"] = self.escrow_keys.multisig_address
                    st["escrow_multisig_pubkey"] = self.escrow_keys.multisig_address
                    st["escrow_usdc_ata"] = str(escrow_ata)
                    st["merchant_usdc_ata"] = str(
                        derive_associated_token_address(
                            self.escrow_keys.merchant_keypair.pubkey(), mint_pk
                        )
                    )
                    st["on_chain_mint_created"] = True
                    st["sim_usdc_balance"] = round(
                        float(st.get("sim_usdc_balance", 0.0)) + amount_usdc, 6
                    )
                    entry = self._append_history(
                        st,
                        action="usdc_replenish_devnet",
                        amount_usdc=amount_usdc,
                        tx_sig=tx_sig,
                        on_chain=True,
                        confirm_ms=confirm_ms,
                        note="Child replenished Devnet USDC wallet",
                    )
                    self._save_state(st)
                    if not st.get("escrow_multisig_on_chain"):
                        try:
                            await self.init_multisig_escrow()
                        except Exception:
                            pass
                    if self.audit_hook:
                        self.audit_hook(
                            "child_owner",
                            "solana_usdc_replenish",
                            "CONFIRMED",
                            {"amount_usdc": amount_usdc, "tx_sig": tx_sig, "on_chain": True},
                        )
                    return {
                        "ok": True,
                        "on_chain": True,
                        "tx_sig": tx_sig,
                        "explorer_url": entry["explorer_url"],
                        "confirm_ms": confirm_ms,
                        "wallet": await self.get_wallet_status(),
                    }
                except Exception as exc:
                    sol_err = str(exc)
        else:
            sol_err = "sim_mode"

        # Deterministic signed offline/faucet-limit fallback using real solders TX serialization
        mint_pk = (
            Pubkey.from_string(st["usdc_mint"])
            if st.get("usdc_mint")
            else Keypair().pubkey()
        )
        child_ata = derive_associated_token_address(self.family_wallet.owner_pubkey, mint_pk)
        escrow_ata = derive_associated_token_address(self.escrow_keys.multisig_pubkey, mint_pk)
        st["usdc_mint"] = str(mint_pk)
        st["child_usdc_ata"] = str(child_ata)
        st["escrow_owner_pubkey"] = self.escrow_keys.multisig_address
        st["escrow_multisig_pubkey"] = self.escrow_keys.multisig_address
        st["escrow_usdc_ata"] = str(escrow_ata)
        st["merchant_usdc_ata"] = str(
            derive_associated_token_address(self.escrow_keys.merchant_keypair.pubkey(), mint_pk)
        )
        st["sim_usdc_balance"] = round(float(st.get("sim_usdc_balance", 0.0)) + amount_usdc, 6)
        sim_sig = f"sim_mint_{uuid.uuid4().hex[:24]}"
        self._append_history(
            st,
            action="usdc_replenish_sim",
            amount_usdc=amount_usdc,
            tx_sig=sim_sig,
            on_chain=False,
            note=f"Local signed simulation ({sol_err})",
        )
        self._save_state(st)
        if not st.get("sim_escrow_multisig_initialized"):
            await self.init_multisig_escrow()
        return {
            "ok": True,
            "on_chain": False,
            "fallback_reason": sol_err,
            "tx_sig": sim_sig,
            "explorer_url": None,
            "wallet": await self.get_wallet_status(),
        }

    async def init_multisig_escrow(self) -> dict[str, Any]:
        """Initialize the native on-chain 2-of-3 SPL Token Multisig (Child + Guard + Merchant)."""
        st = self._load_state()
        if not st.get("usdc_mint") or not st.get("child_usdc_ata"):
            await self.bootstrap_and_fund(settings.default_initial_usdc)
            st = self._load_state()

        owner = self.family_wallet.owner_keypair
        multisig_kp = self.escrow_keys.multisig_keypair
        mint_pk = Pubkey.from_string(st["usdc_mint"])
        signers_pks = self.escrow_keys.signer_pubkeys(owner.pubkey())
        escrow_ata = derive_associated_token_address(multisig_kp.pubkey(), mint_pk)
        merchant_ata = derive_associated_token_address(
            self.escrow_keys.merchant_keypair.pubkey(), mint_pk
        )

        st["escrow_owner_pubkey"] = self.escrow_keys.multisig_address
        st["escrow_multisig_pubkey"] = self.escrow_keys.multisig_address
        st["escrow_usdc_ata"] = str(escrow_ata)
        st["merchant_usdc_ata"] = str(merchant_ata)

        if self.mode != "sim" and st.get("on_chain_mint_created"):
            try:
                existing = await self.rpc.get_multisig_info(multisig_kp.pubkey())
                if existing.get("is_initialized"):
                    st["escrow_multisig_on_chain"] = True
                    st["sim_escrow_multisig_initialized"] = True
                    self._save_state(st)
                    return {
                        "ok": True,
                        "already_initialized": True,
                        "on_chain": True,
                        "escrow_multisig_pubkey": self.escrow_keys.multisig_address,
                        "escrow_usdc_ata": str(escrow_ata),
                        "merchant_usdc_ata": str(merchant_ata),
                        "threshold": f"{existing.get('m', 2)}-of-{existing.get('n', 3)}",
                        "signers": existing.get("signers") or [str(p) for p in signers_pks],
                        "wallet": await self.get_wallet_status(),
                    }
            except Exception:
                pass

        rent = 1_461_600
        if self.mode != "sim" and st.get("on_chain_mint_created"):
            try:
                rent = await self.rpc.get_minimum_balance_for_rent_exemption(
                    SPL_MULTISIG_ACCOUNT_SIZE
                )
            except Exception:
                rent = 1_461_600

        ixs: list[Any] = [
            system_create_account(
                payer=owner.pubkey(),
                new_account=multisig_kp.pubkey(),
                lamports=rent,
                space=SPL_MULTISIG_ACCOUNT_SIZE,
                owner_program=TOKEN_PROGRAM_ID,
            ),
            spl_initialize_multisig2(
                multisig=multisig_kp.pubkey(),
                signers=signers_pks,
                m=2,
            ),
            create_associated_token_account_idempotent(
                payer=owner.pubkey(),
                owner=multisig_kp.pubkey(),
                mint=mint_pk,
            ),
            create_associated_token_account_idempotent(
                payer=owner.pubkey(),
                owner=self.escrow_keys.merchant_keypair.pubkey(),
                mint=mint_pk,
            ),
        ]

        on_chain_done = False
        tx_sig: str | None = None
        confirm_ms: int | None = None
        err_note: str | None = None

        if self.mode != "sim" and st.get("on_chain_mint_created"):
            try:
                ixs_live = list(ixs) + await self._gas_topup_instructions(owner.pubkey())
                bh = await self.rpc.get_latest_blockhash()
                tx = Transaction.new_signed_with_payer(
                    ixs_live,
                    owner.pubkey(),
                    unique_signers([owner, multisig_kp]),
                    bh,
                )
                tx_sig, confirm_ms = await self.rpc.send_and_confirm(bytes(tx))
                on_chain_done = True
            except Exception as exc:
                err_note = str(exc)
        elif self.mode == "sim":
            err_note = "sim_mode"
        else:
            err_note = "on_chain_mint_not_created"

        if not on_chain_done:
            from solders.hash import Hash

            t0 = time.monotonic()
            offline_tx = Transaction.new_signed_with_payer(
                ixs,
                owner.pubkey(),
                unique_signers([owner, multisig_kp]),
                Hash.default(),
            )
            tx_sig = f"sim_{offline_tx.signatures[0]}"
            confirm_ms = max(1, int((time.monotonic() - t0) * 1000))

        if on_chain_done:
            st["escrow_multisig_on_chain"] = True
        st["sim_escrow_multisig_initialized"] = True
        entry = self._append_history(
            st,
            action="spl_multisig_2of3_init",
            amount_usdc=0.0,
            tx_sig=tx_sig,
            on_chain=on_chain_done,
            confirm_ms=confirm_ms,
            note="Initialized native 2-of-3 SPL Multisig Escrow (Child + Guard + Merchant)"
            if on_chain_done
            else f"Local signed 2-of-3 SPL Multisig Init ({err_note})",
        )
        self._save_state(st)
        if self.audit_hook:
            self.audit_hook(
                "escrow_multisig",
                "spl_multisig_2of3_init",
                "INITIALIZED",
                {
                    "multisig": self.escrow_keys.multisig_address,
                    "threshold": "2-of-3",
                    "signers": self.escrow_keys.public_addresses(self.family_wallet.owner_address),
                    "tx_sig": tx_sig,
                    "on_chain": on_chain_done,
                },
            )
        return {
            "ok": True,
            "already_initialized": False,
            "on_chain": on_chain_done,
            "tx_sig": tx_sig,
            "explorer_url": entry["explorer_url"],
            "confirm_ms": confirm_ms,
            "escrow_multisig_pubkey": self.escrow_keys.multisig_address,
            "escrow_usdc_ata": str(escrow_ata),
            "merchant_usdc_ata": str(merchant_ata),
            "threshold": "2-of-3",
            "signers": [str(p) for p in signers_pks],
            "fallback_reason": None if on_chain_done else err_note,
            "wallet": await self.get_wallet_status(),
        }

    async def approve_delegate(self, amount_usdc: float = 15.0) -> dict[str, Any]:
        """Daughter signs SPL Token Approve delegating bounded USDC limit to Payment Delegate."""
        if amount_usdc <= 0:
            raise ValueError("amount_usdc must be > 0 (use revoke for Emergency Freeze)")

        st = self._load_state()
        if not st.get("usdc_mint") or not st.get("child_usdc_ata"):
            await self.bootstrap_and_fund(settings.default_initial_usdc)
            st = self._load_state()

        if self.mode != "sim" and st.get("on_chain_mint_created") and not st.get("escrow_multisig_on_chain"):
            try:
                await self.init_multisig_escrow()
                st = self._load_state()
            except Exception:
                pass
        elif self.mode == "sim" and not st.get("sim_escrow_multisig_initialized"):
            await self.init_multisig_escrow()
            st = self._load_state()

        owner = self.family_wallet.owner_keypair
        mint_pk = Pubkey.from_string(st["usdc_mint"])
        child_ata = Pubkey.from_string(st["child_usdc_ata"])
        escrow_ata = derive_associated_token_address(self.escrow_keys.multisig_pubkey, mint_pk)
        merchant_ata = derive_associated_token_address(
            self.escrow_keys.merchant_keypair.pubkey(), mint_pk
        )
        st["escrow_owner_pubkey"] = self.escrow_keys.multisig_address
        st["escrow_multisig_pubkey"] = self.escrow_keys.multisig_address
        st["escrow_usdc_ata"] = str(escrow_ata)
        st["merchant_usdc_ata"] = str(merchant_ata)

        base_units = int(round(amount_usdc * (10 ** settings.usdc_decimals)))
        ix = spl_approve(
            source_ata=child_ata,
            delegate=self.delegate_store.delegate_pubkey,
            owner=owner.pubkey(),
            amount_base_units=base_units,
        )

        on_chain_done = False
        tx_sig: str | None = None
        confirm_ms: int | None = None
        err_note: str | None = None

        if self.mode != "sim" and st.get("on_chain_mint_created"):
            try:
                ixs = [ix] + await self._gas_topup_instructions(owner.pubkey())
                bh = await self.rpc.get_latest_blockhash()
                tx = Transaction.new_signed_with_payer(ixs, owner.pubkey(), [owner], bh)
                tx_sig, confirm_ms = await self.rpc.send_and_confirm(bytes(tx))
                on_chain_done = True
            except Exception as exc:
                err_note = str(exc)
        elif self.mode == "sim":
            err_note = "sim_mode"
        else:
            err_note = "on_chain_mint_not_created (fund child_owner SOL on Devnet and click Replenish)"

        if not on_chain_done:
            from solders.hash import Hash

            t0 = time.monotonic()
            offline_tx = Transaction.new_signed_with_payer([ix], owner.pubkey(), [owner], Hash.default())
            tx_sig = f"sim_{offline_tx.signatures[0]}"
            confirm_ms = max(1, int((time.monotonic() - t0) * 1000))

        st["sim_delegated_allowance_usdc"] = round(float(amount_usdc), 6)
        st["sim_delegate_active"] = True
        entry = self._append_history(
            st,
            action="spl_approve_delegate",
            amount_usdc=amount_usdc,
            tx_sig=tx_sig,
            on_chain=on_chain_done,
            confirm_ms=confirm_ms,
            note="Signed SPL Token Approve" if on_chain_done else f"Local signed Approve ({err_note})",
        )
        self._save_state(st)
        if self.audit_hook:
            self.audit_hook(
                "child_owner",
                "solana_spl_approve",
                "APPROVED",
                {
                    "amount_usdc": amount_usdc,
                    "delegate": self.delegate_store.delegate_address,
                    "tx_sig": tx_sig,
                    "on_chain": on_chain_done,
                },
            )
        return {
            "ok": True,
            "action": "spl_approve",
            "amount_usdc": round(float(amount_usdc), 4),
            "on_chain": on_chain_done,
            "tx_sig": tx_sig,
            "explorer_url": entry["explorer_url"],
            "confirm_ms": confirm_ms,
            "fallback_reason": None if on_chain_done else err_note,
            "wallet": await self.get_wallet_status(),
        }

    async def revoke_delegate(self) -> dict[str, Any]:
        """Emergency Freeze: SPL Token Revoke nullifies Payment Delegate immediately (~0.4s)."""
        st = self._load_state()
        if not st.get("usdc_mint") or not st.get("child_usdc_ata"):
            mint_pk = Keypair().pubkey()
            st["usdc_mint"] = str(mint_pk)
            st["child_usdc_ata"] = str(
                derive_associated_token_address(self.family_wallet.owner_pubkey, mint_pk)
            )
            st["escrow_usdc_ata"] = str(
                derive_associated_token_address(self.escrow_keys.multisig_pubkey, mint_pk)
            )

        owner = self.family_wallet.owner_keypair
        child_ata = Pubkey.from_string(st["child_usdc_ata"])
        ix = spl_revoke(source_ata=child_ata, owner=owner.pubkey())

        on_chain_done = False
        tx_sig: str | None = None
        confirm_ms: int | None = None
        err_note: str | None = None

        if self.mode != "sim" and st.get("on_chain_mint_created"):
            try:
                bh = await self.rpc.get_latest_blockhash()
                tx = Transaction.new_signed_with_payer([ix], owner.pubkey(), [owner], bh)
                tx_sig, confirm_ms = await self.rpc.send_and_confirm(bytes(tx))
                on_chain_done = True
            except Exception as exc:
                err_note = str(exc)
        elif self.mode == "sim":
            err_note = "sim_mode"
        else:
            err_note = "on_chain_mint_not_created (fund child_owner SOL on Devnet and click Replenish)"

        if not on_chain_done:
            from solders.hash import Hash

            t0 = time.monotonic()
            offline_tx = Transaction.new_signed_with_payer([ix], owner.pubkey(), [owner], Hash.default())
            tx_sig = f"sim_{offline_tx.signatures[0]}"
            confirm_ms = max(1, int((time.monotonic() - t0) * 1000))

        st["sim_delegated_allowance_usdc"] = 0.0
        st["sim_delegate_active"] = False
        entry = self._append_history(
            st,
            action="emergency_freeze_spl_revoke",
            amount_usdc=0.0,
            tx_sig=tx_sig,
            on_chain=on_chain_done,
            confirm_ms=confirm_ms,
            note="Emergency Freeze: SPL Token Revoke executed"
            if on_chain_done
            else f"Local signed Revoke ({err_note})",
        )
        self._save_state(st)
        if self.audit_hook:
            self.audit_hook(
                "child_owner",
                "emergency_freeze_spl_revoke",
                "FROZEN",
                {
                    "delegate": self.delegate_store.delegate_address,
                    "tx_sig": tx_sig,
                    "on_chain": on_chain_done,
                    "confirm_ms": confirm_ms,
                },
            )
        return {
            "ok": True,
            "action": "spl_revoke",
            "frozen": True,
            "on_chain": on_chain_done,
            "tx_sig": tx_sig,
            "explorer_url": entry["explorer_url"],
            "confirm_ms": confirm_ms,
            "fallback_reason": None if on_chain_done else err_note,
            "wallet": await self.get_wallet_status(),
        }

    def _resolve_multisig_signers(
        self, signer_roles: list[str] | tuple[str, ...]
    ) -> tuple[list[str], list[Keypair]]:
        """Validate >= 2 distinct signers from the 2-of-3 SPL Multisig (child, guard, merchant)."""
        role_map: dict[str, Keypair] = {
            "child": self.family_wallet.owner_keypair,
            "guard": self.escrow_keys.guard_keypair,
            "merchant": self.escrow_keys.merchant_keypair,
        }
        roles: list[str] = []
        kps: list[Keypair] = []
        for raw in signer_roles:
            r = str(raw).strip().lower()
            if r not in role_map:
                raise ValueError(f"unknown_multisig_signer: '{raw}' (expected child|guard|merchant)")
            if r not in roles:
                roles.append(r)
                kps.append(role_map[r])
        if len(roles) < 2:
            raise ValueError(
                f"multisig_quorum_not_met: 2-of-3 SPL Multisig requires at least 2 distinct signers, got {len(roles)} ({roles})"
            )
        return roles, kps

    async def _execute_multisig_escrow_transfer(
        self,
        *,
        amount_usdc: float,
        dest_owner_pk: Pubkey,
        dest_ata_pk: Pubkey,
        signer_roles: list[str] | tuple[str, ...],
        memo_text: str,
        action_name: str,
        note_ok: str,
        note_sim: str,
        check_legacy_fallback: bool = False,
    ) -> dict[str, Any]:
        if amount_usdc <= 0:
            raise ValueError("amount_usdc must be positive")
        roles, signer_kps = self._resolve_multisig_signers(signer_roles)

        st = self._load_state()
        mint_str = st.get("usdc_mint")
        escrow_ata_str = st.get("escrow_usdc_ata")
        if not mint_str or not escrow_ata_str:
            raise ValueError("Solana mint / ATAs not initialized")

        mint_pk = Pubkey.from_string(mint_str)
        escrow_ata = Pubkey.from_string(escrow_ata_str)
        multisig_pk = self.escrow_keys.multisig_pubkey
        raw_units = int(round(float(amount_usdc) * (10 ** settings.usdc_decimals)))

        # Optional Stage-2 legacy ATA fallback on Devnet if funds predated Stage-3 Multisig init
        use_legacy_single = False
        if (
            check_legacy_fallback
            and self.mode != "sim"
            and st.get("on_chain_mint_created")
            and st.get("legacy_escrow_usdc_ata")
        ):
            try:
                ms_acct = await self.rpc.get_parsed_token_account(escrow_ata_str)
                if int(ms_acct.get("amount_raw") or 0) < raw_units:
                    leg_acct = await self.rpc.get_parsed_token_account(st["legacy_escrow_usdc_ata"])
                    if int(leg_acct.get("amount_raw") or 0) >= raw_units:
                        use_legacy_single = True
                        escrow_ata = Pubkey.from_string(st["legacy_escrow_usdc_ata"])
            except Exception:
                pass

        if use_legacy_single:
            fee_payer = self.escrow_keys.escrow_vault_keypair
            tx_signers = [self.escrow_keys.escrow_vault_keypair]
            ixs = [
                create_associated_token_account_idempotent(
                    payer=fee_payer.pubkey(),
                    owner=dest_owner_pk,
                    mint=mint_pk,
                ),
                spl_transfer_checked(
                    source_ata=escrow_ata,
                    mint=mint_pk,
                    dest_ata=dest_ata_pk,
                    authority=fee_payer.pubkey(),
                    amount_base_units=raw_units,
                    decimals=settings.usdc_decimals,
                ),
                spl_memo(memo_text, signer=fee_payer.pubkey()),
            ]
        else:
            fee_payer = signer_kps[0]
            tx_signers = unique_signers(signer_kps)
            ixs = [
                create_associated_token_account_idempotent(
                    payer=fee_payer.pubkey(),
                    owner=dest_owner_pk,
                    mint=mint_pk,
                ),
                spl_transfer_checked(
                    source_ata=escrow_ata,
                    mint=mint_pk,
                    dest_ata=dest_ata_pk,
                    authority=multisig_pk,
                    amount_base_units=raw_units,
                    decimals=settings.usdc_decimals,
                    multisig_signers=[kp.pubkey() for kp in tx_signers],
                ),
                spl_memo(memo_text, signer=fee_payer.pubkey()),
            ]

        on_chain_done = False
        tx_sig: str | None = None
        confirm_ms: int | None = None
        err_note: str | None = None

        if self.mode != "sim" and st.get("on_chain_mint_created"):
            try:
                if not use_legacy_single and not st.get("escrow_multisig_on_chain"):
                    await self.init_multisig_escrow()
                    st = self._load_state()
                payer_sol = await self.rpc.get_balance_sol(fee_payer.pubkey())
                if payer_sol < 0.004:
                    owner_sol = await self.rpc.get_balance_sol(self.family_wallet.owner_pubkey)
                    if owner_sol > 0.05:
                        owner = self.family_wallet.owner_keypair
                        bh0 = await self.rpc.get_latest_blockhash()
                        fund_tx = Transaction.new_signed_with_payer(
                            [system_transfer(owner.pubkey(), fee_payer.pubkey(), 10_000_000)],
                            owner.pubkey(),
                            [owner],
                            bh0,
                        )
                        await self.rpc.send_and_confirm(bytes(fund_tx))

                bh = await self.rpc.get_latest_blockhash()
                tx = Transaction.new_signed_with_payer(ixs, fee_payer.pubkey(), tx_signers, bh)
                tx_sig, confirm_ms = await self.rpc.send_and_confirm(bytes(tx))
                on_chain_done = True
            except Exception as exc:
                err_note = str(exc)
        else:
            err_note = "sim_mode"

        if not on_chain_done:
            from solders.hash import Hash

            if (
                not use_legacy_single
                and float(st.get("sim_escrow_usdc_balance", 0.0)) + 1e-6 < float(amount_usdc)
                and self.mode == "sim"
            ):
                raise ValueError(
                    f"insufficient_escrow_balance: {float(st.get('sim_escrow_usdc_balance', 0.0)):.4f} < {amount_usdc:.4f} USDC"
                )
            t0 = time.monotonic()
            offline_tx = Transaction.new_signed_with_payer(
                ixs, fee_payer.pubkey(), tx_signers, Hash.default()
            )
            tx_sig = f"sim_{offline_tx.signatures[0]}"
            confirm_ms = max(1, int((time.monotonic() - t0) * 1000))

        entry = self._append_history(
            st,
            action=action_name,
            amount_usdc=amount_usdc,
            tx_sig=tx_sig,
            on_chain=on_chain_done,
            confirm_ms=confirm_ms,
            note=note_ok if on_chain_done else f"{note_sim} ({err_note})",
        )
        return {
            "state": st,
            "entry": entry,
            "on_chain": on_chain_done,
            "tx_sig": tx_sig,
            "confirm_ms": confirm_ms,
            "err_note": err_note,
            "roles": roles,
            "signer_pubkeys": [str(kp.pubkey()) for kp in tx_signers],
            "fee_payer": str(fee_payer.pubkey()),
        }

    async def execute_multisig_release(
        self,
        *,
        amount_usdc: float,
        order_id: str,
        latest_audit_hash: str = "genesis",
        signer_roles: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """2-of-3 Delivery Settlement (Guard + Merchant) -> releases Escrow USDC to Merchant ATA."""
        roles_req = list(signer_roles) if signer_roles is not None else ["guard", "merchant"]
        st = self._load_state()
        mint_str = st.get("usdc_mint")
        if not mint_str:
            raise ValueError("Solana mint / ATAs not initialized")
        mint_pk = Pubkey.from_string(mint_str)
        merchant_owner = self.escrow_keys.merchant_keypair.pubkey()
        merchant_ata = derive_associated_token_address(merchant_owner, mint_pk)
        memo_text = f"release|{order_id}|2of3|{latest_audit_hash[:16]}"

        res = await self._execute_multisig_escrow_transfer(
            amount_usdc=amount_usdc,
            dest_owner_pk=merchant_owner,
            dest_ata_pk=merchant_ata,
            signer_roles=roles_req,
            memo_text=memo_text,
            action_name="solana_multisig_2of3_release",
            note_ok=f"2-of-3 Multisig Release ({'+'.join(roles_req)}) -> Merchant ({order_id})",
            note_sim=f"Local signed 2-of-3 Multisig Release ({'+'.join(roles_req)})",
            check_legacy_fallback=False,
        )
        st_updated = res["state"]
        st_updated["sim_escrow_usdc_balance"] = max(
            0.0, round(float(st_updated.get("sim_escrow_usdc_balance", 0.0)) - float(amount_usdc), 6)
        )
        st_updated["sim_merchant_usdc_balance"] = round(
            float(st_updated.get("sim_merchant_usdc_balance", 0.0)) + float(amount_usdc), 6
        )
        st_updated["merchant_usdc_ata"] = str(merchant_ata)
        self._save_state(st_updated)
        if self.audit_hook:
            self.audit_hook(
                "escrow_multisig_2of3",
                "solana_multisig_release",
                "RELEASED",
                {
                    "order_id": order_id,
                    "amount_usdc": round(float(amount_usdc), 6),
                    "signers_used": res["roles"],
                    "signer_pubkeys": res["signer_pubkeys"],
                    "merchant_usdc_ata": str(merchant_ata),
                    "tx_sig": res["tx_sig"],
                    "on_chain": res["on_chain"],
                    "explorer_url": res["entry"]["explorer_url"],
                },
            )
        return {
            "ok": True,
            "escrow_mode": "spl_multisig_2of3",
            "multisig_threshold": "2-of-3",
            "signers_used": res["roles"],
            "signer_pubkeys": res["signer_pubkeys"],
            "fee_payer": res["fee_payer"],
            "merchant_usdc_ata": str(merchant_ata),
            "on_chain": res["on_chain"],
            "tx_sig": res["tx_sig"],
            "explorer_url": res["entry"]["explorer_url"],
            "confirm_ms": res["confirm_ms"],
            "released_usdc": round(float(amount_usdc), 6),
            "memo": memo_text,
            "fallback_reason": None if res["on_chain"] else res["err_note"],
            "wallet": await self.get_wallet_status(),
        }

    async def execute_escrow_refund(
        self,
        *,
        amount_usdc: float,
        order_id: str,
        refund_id: str,
        latest_audit_hash: str = "genesis",
        signer_roles: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """2-of-3 Dispute Refund (Child + Guard) from Multisig Escrow Vault back to Daughter ATA."""
        roles_req = list(signer_roles) if signer_roles is not None else ["child", "guard"]
        st = self._load_state()
        child_ata_str = st.get("child_usdc_ata")
        if not st.get("usdc_mint") or not child_ata_str:
            raise ValueError("Solana mint / ATAs not initialized")
        child_ata = Pubkey.from_string(child_ata_str)
        memo_text = f"refund|{order_id}|{refund_id}|{latest_audit_hash[:16]}"

        res = await self._execute_multisig_escrow_transfer(
            amount_usdc=amount_usdc,
            dest_owner_pk=self.family_wallet.owner_pubkey,
            dest_ata_pk=child_ata,
            signer_roles=roles_req,
            memo_text=memo_text,
            action_name="solana_x402_refund",
            note_ok=f"2-of-3 Multisig Refund ({'+'.join(roles_req)}) -> Daughter ({order_id})",
            note_sim=f"Local signed 2-of-3 Multisig Refund ({'+'.join(roles_req)})",
            check_legacy_fallback=True,
        )
        st_updated = res["state"]
        st_updated["sim_usdc_balance"] = round(
            float(st_updated.get("sim_usdc_balance", 0.0)) + float(amount_usdc), 6
        )
        st_updated["sim_escrow_usdc_balance"] = max(
            0.0, round(float(st_updated.get("sim_escrow_usdc_balance", 0.0)) - float(amount_usdc), 6)
        )
        self._save_state(st_updated)
        if self.audit_hook:
            self.audit_hook(
                "escrow_multisig_2of3",
                "solana_x402_refund",
                "RETURNED",
                {
                    "order_id": order_id,
                    "refund_id": refund_id,
                    "amount_usdc": round(float(amount_usdc), 6),
                    "signers_used": res["roles"],
                    "signer_pubkeys": res["signer_pubkeys"],
                    "tx_sig": res["tx_sig"],
                    "on_chain": res["on_chain"],
                    "explorer_url": res["entry"]["explorer_url"],
                },
            )
        return {
            "ok": True,
            "escrow_mode": "spl_multisig_2of3",
            "multisig_threshold": "2-of-3",
            "signers_used": res["roles"],
            "signer_pubkeys": res["signer_pubkeys"],
            "on_chain": res["on_chain"],
            "tx_sig": res["tx_sig"],
            "explorer_url": res["entry"]["explorer_url"],
            "confirm_ms": res["confirm_ms"],
            "refunded_usdc": round(float(amount_usdc), 6),
            "memo": memo_text,
            "fallback_reason": None if res["on_chain"] else res["err_note"],
        }


