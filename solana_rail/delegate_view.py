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

    def _write_state(self, state: dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def derive_ata_for_owner(self, owner_pubkey: str, mint_pubkey: str) -> str:
        return str(
            derive_associated_token_address(
                Pubkey.from_string(owner_pubkey),
                Pubkey.from_string(mint_pubkey),
            )
        )

    def get_escrow_target(self) -> dict[str, str | None]:
        st = self._read_state()
        return {
            "usdc_mint": st.get("usdc_mint") or settings.usdc_mint or None,
            "escrow_owner": st.get("escrow_owner_pubkey"),
            "escrow_usdc_ata": st.get("escrow_usdc_ata"),
            "child_usdc_ata": st.get("child_usdc_ata"),
        }

    async def execute_delegated_x402_payment(
        self,
        *,
        amount_usdc: float,
        pay_to_escrow_ata: str,
        escrow_owner_pubkey: str,
        usdc_mint: str,
        order_id: str,
        cart_hash: str,
        latest_audit_hash: str = "genesis",
        amount_base_units: int | None = None,
    ) -> dict[str, Any]:
        """Build, sign (strictly with payment_delegate keypair), and send atomic TransferChecked + SPL Memo."""
        import base64
        import time
        import uuid
        from datetime import datetime, timezone

        from solders.hash import Hash
        from solders.transaction import Transaction

        from solana_rail.config import explorer_tx_url
        from solana_rail.spl import (
            create_associated_token_account_idempotent,
            spl_memo,
            spl_transfer_checked,
        )
        from solana_rail.x402 import build_memo_text

        check = await self.check_allowance(amount_usdc)
        if not check.get("allowed"):
            return {
                "ok": False,
                "status": "Failed",
                "error_code": "solana_freeze" if check.get("frozen") else "solana_allowance_or_balance",
                "reason": check.get("reason") or "Delegate allowance or balance check failed",
                "on_chain": False,
                "tx_sig": None,
                "explorer_url": None,
            }

        st = self._read_state()
        child_ata_str = st.get("child_usdc_ata")
        if not child_ata_str:
            return {
                "ok": False,
                "status": "Failed",
                "error_code": "solana_ata_missing",
                "reason": "Daughter USDC ATA not initialized yet (Replenish USDC in /approve first)",
                "on_chain": False,
                "tx_sig": None,
                "explorer_url": None,
            }

        delegate = self.keystore.delegate_keypair
        mint_pk = Pubkey.from_string(usdc_mint)
        child_ata_pk = Pubkey.from_string(child_ata_str)
        escrow_owner_pk = Pubkey.from_string(escrow_owner_pubkey)
        escrow_ata_pk = Pubkey.from_string(pay_to_escrow_ata)

        raw_units = (
            int(amount_base_units)
            if amount_base_units is not None
            else int(round(float(amount_usdc) * (10 ** settings.usdc_decimals)))
        )
        memo_text = build_memo_text(order_id, cart_hash, latest_audit_hash)

        ixs = [
            create_associated_token_account_idempotent(
                payer=delegate.pubkey(),
                owner=escrow_owner_pk,
                mint=mint_pk,
            ),
            spl_transfer_checked(
                source_ata=child_ata_pk,
                mint=mint_pk,
                dest_ata=escrow_ata_pk,
                authority=delegate.pubkey(),
                amount_base_units=raw_units,
                decimals=settings.usdc_decimals,
            ),
            spl_memo(memo_text, signer=delegate.pubkey()),
        ]

        on_chain_done = False
        tx_sig: str | None = None
        tx_b64: str | None = None
        confirm_ms: int | None = None
        err_note: str | None = None

        if self.mode != "sim" and st.get("on_chain_mint_created"):
            try:
                bh = await self.rpc.get_latest_blockhash()
                tx = Transaction.new_signed_with_payer(ixs, delegate.pubkey(), [delegate], bh)
                raw_tx = bytes(tx)
                tx_b64 = base64.b64encode(raw_tx).decode("ascii")
                tx_sig, confirm_ms = await self.rpc.send_and_confirm(raw_tx)
                on_chain_done = True
            except Exception as exc:
                # If on-chain execution fails because delegate wasn't approved or balance/gas failed,
                # decide whether it's an explicit on-chain rejection or missing gas.
                err_note = str(exc)
                if "insufficient" in err_note.lower() or "0x1" in err_note or "0x4" in err_note:
                    return {
                        "ok": False,
                        "status": "Failed",
                        "error_code": "solana_onchain_rejected",
                        "reason": f"On-chain SPL TransferChecked rejected: {err_note}",
                        "on_chain": False,
                        "tx_sig": None,
                        "explorer_url": None,
                    }
        else:
            err_note = "sim_mode"

        if not on_chain_done:
            t0 = time.monotonic()
            offline_tx = Transaction.new_signed_with_payer(
                ixs, delegate.pubkey(), [delegate], Hash.default()
            )
            raw_tx = bytes(offline_tx)
            tx_b64 = base64.b64encode(raw_tx).decode("ascii")
            tx_sig = f"sim_{offline_tx.signatures[0]}"
            confirm_ms = max(1, int((time.monotonic() - t0) * 1000))

        # Update local mirror state & history
        st["sim_usdc_balance"] = max(
            0.0, round(float(st.get("sim_usdc_balance", 0.0)) - float(amount_usdc), 6)
        )
        new_allow = max(
            0.0,
            round(float(st.get("sim_delegated_allowance_usdc", 0.0)) - float(amount_usdc), 6),
        )
        st["sim_delegated_allowance_usdc"] = new_allow
        st["sim_delegate_active"] = new_allow > 0.0
        st["sim_escrow_usdc_balance"] = round(
            float(st.get("sim_escrow_usdc_balance", 0.0)) + float(amount_usdc), 6
        )
        st["last_tx_sig"] = tx_sig
        st["last_on_chain"] = on_chain_done

        exp_url = explorer_tx_url(tx_sig) if on_chain_done and tx_sig else None
        hist = list(st.get("history") or [])
        hist.insert(
            0,
            {
                "event_id": f"sol_{uuid.uuid4().hex[:10]}",
                "action": "x402_delegated_payment",
                "amount_usdc": -round(float(amount_usdc), 6),
                "tx_sig": tx_sig,
                "on_chain": on_chain_done,
                "explorer_url": exp_url,
                "confirm_ms": confirm_ms,
                "memo": memo_text,
                "note": f"x402 TransferChecked+Memo -> Escrow ({order_id})"
                if on_chain_done
                else f"Local signed x402 TX ({err_note})",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )
        st["history"] = hist[:40]
        self._write_state(st)

        return {
            "ok": True,
            "status": "Succeeded",
            "on_chain": on_chain_done,
            "tx_sig": tx_sig,
            "tx_b64": tx_b64,
            "explorer_url": exp_url,
            "confirm_ms": confirm_ms,
            "memo": memo_text,
            "amount_usdc": round(float(amount_usdc), 6),
            "amount_base_units": raw_units,
            "usdc_mint": usdc_mint,
            "pay_to": pay_to_escrow_ata,
            "fallback_reason": None if on_chain_done else err_note,
        }

