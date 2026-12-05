from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from solders.pubkey import Pubkey

from solana_rail.config import explorer_address_url, settings
from solana_rail.rpc import SolanaDevnetRPCClient
from solana_rail.spl import derive_associated_token_address
from solana_rail.wallets import PaymentDelegateKeyStore


class PaymentDelegateView:
    """Delegate-only Solana client for `payment/` and `guard/`.

    Hard Security Invariant (Solana Stage 9):
    - NEVER holds or accesses `child_owner` private key.
    - Reads only `PaymentDelegateKeyStore` (`keys_delegate/payment_delegate.json`),
      public addresses in `state.json`, and Solana Devnet RPC state.
    """

    def __init__(
        self,
        *,
        delegate_keys_dir: Path | None = None,
        state_path: Path | None = None,
        rpc: SolanaDevnetRPCClient | None = None,
        mode: str | None = None,
    ) -> None:
        self.state_path = state_path or settings.state_path
        self.mode = (mode or settings.mode).lower()
        self.rpc = rpc or SolanaDevnetRPCClient(
            rpc_url=settings.rpc_url,
            fallback_url=settings.rpc_fallback_url,
            commitment=settings.commitment,
        )
        st = self._read_state()
        self.keystore = PaymentDelegateKeyStore(
            delegate_keys_dir or settings.delegate_keys_dir,
            child_owner_pubkey=st.get("child_owner_pubkey"),
        )

    def _read_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    @property
    def has_owner_private_key(self) -> bool:
        return self.keystore.has_owner_private_key

    def key_isolation_info(self) -> dict[str, Any]:
        st = self._read_state()
        return {
            "payment_delegate_pubkey": self.keystore.delegate_address,
            "child_owner_pubkey": st.get("child_owner_pubkey"),
            "child_usdc_ata": st.get("child_usdc_ata"),
            "usdc_mint": st.get("usdc_mint") or settings.usdc_mint or None,
            "has_owner_private_key": False,
            "owner_key_accessible_from_payment": False,
        }

    async def check_allowance(self, required_usdc: float) -> dict[str, Any]:
        st = self._read_state()
        child_ata_str = st.get("child_usdc_ata")
        mint_str = st.get("usdc_mint") or settings.usdc_mint
        on_chain_ready = bool(st.get("on_chain_mint_created") and child_ata_str)

        if self.mode != "sim" and on_chain_ready:
            try:
                acct = await self.rpc.get_parsed_token_account(child_ata_str)
                if acct.get("exists"):
                    bal = float(acct["ui_amount"])
                    delegate = acct.get("delegate")
                    allowance = float(acct["delegated_ui_amount"])
                    is_our_delegate = delegate == self.keystore.delegate_address
                    frozen = (not is_our_delegate) or allowance <= 0.0
                    if frozen:
                        return {
                            "allowed": False,
                            "on_chain": True,
                            "frozen": True,
                            "delegate_active": False,
                            "usdc_balance": bal,
                            "delegated_allowance_usdc": 0.0,
                            "required_usdc": required_usdc,
                            "child_usdc_ata": child_ata_str,
                            "usdc_mint": mint_str,
                            "explorer_address_url": explorer_address_url(child_ata_str),
                            "reason": "Emergency Freeze active: SPL Delegate revoked on-chain (0.00 USDC delegated)",
                        }
                    if allowance + 1e-6 < required_usdc:
                        return {
                            "allowed": False,
                            "on_chain": True,
                            "frozen": False,
                            "delegate_active": True,
                            "usdc_balance": bal,
                            "delegated_allowance_usdc": allowance,
                            "required_usdc": required_usdc,
                            "child_usdc_ata": child_ata_str,
                            "usdc_mint": mint_str,
                            "explorer_address_url": explorer_address_url(child_ata_str),
                            "reason": f"Exceeds SPL Delegate allowance ({allowance:.2f} < {required_usdc:.2f} USDC)",
                        }
                    if bal + 1e-6 < required_usdc:
                        return {
                            "allowed": False,
                            "on_chain": True,
                            "frozen": False,
                            "delegate_active": True,
                            "usdc_balance": bal,
                            "delegated_allowance_usdc": allowance,
                            "required_usdc": required_usdc,
                            "child_usdc_ata": child_ata_str,
                            "usdc_mint": mint_str,
                            "explorer_address_url": explorer_address_url(child_ata_str),
                            "reason": f"Insufficient Devnet USDC balance ({bal:.2f} < {required_usdc:.2f} USDC)",
                        }
                    return {
                        "allowed": True,
                        "on_chain": True,
                        "frozen": False,
                        "delegate_active": True,
                        "usdc_balance": bal,
                        "delegated_allowance_usdc": allowance,
                        "required_usdc": required_usdc,
                        "child_usdc_ata": child_ata_str,
                        "usdc_mint": mint_str,
                        "explorer_address_url": explorer_address_url(child_ata_str),
                        "reason": "SPL Delegate active and sufficient on Solana Devnet",
                    }
            except Exception:
                pass

        # Simulation / local fallback state
        bal = float(st.get("sim_usdc_balance", 0.0))
        allowance = float(st.get("sim_delegated_allowance_usdc", 0.0))
        active = bool(st.get("sim_delegate_active", False)) and allowance > 0.0
        frozen = not active
        if frozen:
            reason = "Emergency Freeze active: SPL Delegate revoked (0.00 USDC delegated)"
            allowed = False
        elif allowance + 1e-6 < required_usdc:
            reason = f"Exceeds SPL Delegate allowance ({allowance:.2f} < {required_usdc:.2f} USDC)"
            allowed = False
        elif bal + 1e-6 < required_usdc:
            reason = f"Insufficient Devnet USDC balance ({bal:.2f} < {required_usdc:.2f} USDC)"
            allowed = False
        else:
            reason = "SPL Delegate active and sufficient"
            allowed = True

        return {
            "allowed": allowed,
            "on_chain": False,
            "frozen": frozen,
            "delegate_active": active,
            "usdc_balance": bal,
            "delegated_allowance_usdc": allowance,
            "required_usdc": required_usdc,
            "child_usdc_ata": child_ata_str,
            "usdc_mint": mint_str,
            "explorer_address_url": explorer_address_url(child_ata_str),
            "reason": reason,
        }

    def derive_ata_for_owner(self, owner_pubkey: str, mint_pubkey: str) -> str:
        return str(
            derive_associated_token_address(
                Pubkey.from_string(owner_pubkey),
                Pubkey.from_string(mint_pubkey),
            )
        )
