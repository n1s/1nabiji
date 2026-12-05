from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from solders.keypair import Keypair
from solders.pubkey import Pubkey


def load_or_create_keypair(path: Path) -> Keypair:
    """Load a standard 64-byte Solana CLI JSON keypair or create one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list) and len(raw) == 64:
            return Keypair.from_bytes(bytes(raw))
    kp = Keypair()
    path.write_text(json.dumps(list(bytes(kp))), encoding="utf-8")
    return kp


class FamilyOwnerWallet:
    """Holds ONLY the child/daughter Owner keypair for Family Cabinet actions.

    Used strictly by Family Cabinet operations:
    - Devnet USDC top-up / mint (demo)
    - SPL Token Approve (delegate spending allowance to Payment)
    - SPL Token Revoke (Emergency Freeze kill switch)
    - Stage 11 Dispute 2-of-3 co-sign
    """

    def __init__(self, keys_dir: Path) -> None:
        self.keys_dir = keys_dir
        self._owner_path = keys_dir / "child_owner.json"
        self.owner_keypair = load_or_create_keypair(self._owner_path)

    @property
    def owner_pubkey(self) -> Pubkey:
        return self.owner_keypair.pubkey()

    @property
    def owner_address(self) -> str:
        return str(self.owner_keypair.pubkey())


class PaymentDelegateKeyStore:
    """Key-isolated wallet store for the Payment backend.

    Hard Security Invariant (Solana Stage 9):
    - Holds ONLY the restricted `payment_delegate` keypair (gas + delegated spend).
    - NEVER holds, reads, or imports the `child_owner` private key!
    """

    def __init__(
        self,
        delegate_keys_dir: Path,
        *,
        child_owner_pubkey: str | None = None,
    ) -> None:
        self.delegate_keys_dir = delegate_keys_dir
        self._delegate_path = delegate_keys_dir / "payment_delegate.json"
        self.delegate_keypair = load_or_create_keypair(self._delegate_path)
        self.child_owner_pubkey_str = child_owner_pubkey

    @property
    def delegate_pubkey(self) -> Pubkey:
        return self.delegate_keypair.pubkey()

    @property
    def delegate_address(self) -> str:
        return str(self.delegate_keypair.pubkey())

    @property
    def has_owner_private_key(self) -> bool:
        return False

    def public_summary(self) -> dict[str, object]:
        return {
            "payment_delegate_pubkey": self.delegate_address,
            "child_owner_pubkey": self.child_owner_pubkey_str,
            "has_owner_private_key": False,
            "key_isolation": "Payment holds ONLY delegate keypair; child owner key is isolated in Family Cabinet.",
        }


class EscrowMultisigKeyStore:
    """Stage 10/11 Escrow Keystore: Native 2-of-3 SPL Multisig (Child + Guard + Merchant)."""

    def __init__(self, escrow_keys_dir: Path) -> None:
        self.escrow_keys_dir = escrow_keys_dir
        self.guard_keypair = load_or_create_keypair(escrow_keys_dir / "guard_signer.json")
        self.merchant_keypair = load_or_create_keypair(escrow_keys_dir / "merchant_signer.json")
        self.escrow_vault_keypair = load_or_create_keypair(escrow_keys_dir / "escrow_vault.json")
        self.multisig_keypair = load_or_create_keypair(escrow_keys_dir / "escrow_multisig.json")

    @property
    def escrow_owner_pubkey(self) -> Pubkey:
        return self.multisig_keypair.pubkey()

    @property
    def escrow_owner_address(self) -> str:
        return str(self.multisig_keypair.pubkey())

    @property
    def multisig_pubkey(self) -> Pubkey:
        return self.multisig_keypair.pubkey()

    @property
    def multisig_address(self) -> str:
        return str(self.multisig_keypair.pubkey())

    def signer_pubkeys(self, child_owner_pubkey: Pubkey) -> list[Pubkey]:
        return [child_owner_pubkey, self.guard_keypair.pubkey(), self.merchant_keypair.pubkey()]

    def public_addresses(self, child_owner_address: str) -> dict[str, str]:
        return {
            "child_signer": child_owner_address,
            "guard_signer": str(self.guard_keypair.pubkey()),
            "merchant_signer": str(self.merchant_keypair.pubkey()),
            "escrow_multisig": self.multisig_address,
            "escrow_vault": str(self.escrow_vault_keypair.pubkey()),
        }


def assert_no_owner_key_overlap(
    family: FamilyOwnerWallet, delegate: PaymentDelegateKeyStore
) -> bool:
    return (
        family.owner_address != delegate.delegate_address
        and family._owner_path.resolve() != delegate._delegate_path.resolve()
        and not delegate.has_owner_private_key
    )


def unique_signers(signers: Iterable[Keypair]) -> list[Keypair]:
    seen: set[str] = set()
    out: list[Keypair] = []
    for kp in signers:
        k = str(kp.pubkey())
        if k not in seen:
            seen.add(k)
            out.append(kp)
    return out
