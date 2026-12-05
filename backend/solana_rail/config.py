from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = next(
    (p for p in BASE_DIR.parents if (p / ".env").exists()),
    BASE_DIR.parents[1] if len(BASE_DIR.parents) > 1 else BASE_DIR.parent,
)
load_dotenv(ROOT_DIR / ".env", override=False)


CAIP2_SOLANA_DEVNET = "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1"


@dataclass
class SolanaSettings:
    mode: str = os.getenv("SOLANA_MODE", "devnet").strip().lower()
    rpc_url: str = os.getenv("SOLANA_RPC_URL", "https://api.devnet.solana.com").strip()
    rpc_fallback_url: str = os.getenv(
        "SOLANA_RPC_FALLBACK_URL", "https://api.devnet.solana.com"
    ).strip()
    commitment: str = os.getenv("SOLANA_COMMITMENT", "confirmed").strip()
    usdc_mint: str = os.getenv("SOLANA_USDC_MINT", "").strip()
    usdc_decimals: int = 6
    default_initial_usdc: float = 50.0
    default_delegate_allowance_usdc: float = 15.0

    # Strict key-separation directories (Payment ONLY accesses keys_delegate)
    family_keys_dir: Path = BASE_DIR / "keys_family"
    delegate_keys_dir: Path = BASE_DIR / "keys_delegate"
    escrow_keys_dir: Path = BASE_DIR / "keys_escrow"
    state_path: Path = BASE_DIR / "state.json"


settings = SolanaSettings()


def explorer_tx_url(signature: str | None) -> str | None:
    if not signature:
        return None
    return f"https://explorer.solana.com/tx/{signature}?cluster=devnet"


def explorer_address_url(address: str | None) -> str | None:
    if not address:
        return None
    return f"https://explorer.solana.com/address/{address}?cluster=devnet"
