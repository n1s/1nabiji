from __future__ import annotations

import base64
import json
import struct
from typing import Any

from solders.pubkey import Pubkey
from solders.transaction import Transaction

from solana_rail.config import CAIP2_SOLANA_DEVNET, explorer_tx_url
from solana_rail.rpc import SolanaDevnetRPCClient
from solana_rail.spl import MEMO_PROGRAM_ID, TOKEN_PROGRAM_ID


def encode_x402_header(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def decode_x402_header(header_value: str) -> dict[str, Any]:
    val = header_value.strip()
    if val.startswith("{"):
        return json.loads(val)
    raw = base64.b64decode(val)
    return json.loads(raw.decode("utf-8"))


def build_payment_required_payload(
    *,
    order_id: str,
    cart_id: str,
    cart_hash: str,
    amount_gel: float,
    amount_usdc: float,
    usdc_mint: str,
    escrow_ata: str,
    escrow_owner: str,
    decimals: int = 6,
) -> dict[str, Any]:
    base_units = int(round(float(amount_usdc) * (10**decimals)))
    return {
        "x402Version": 2,
        "scheme": "exact",
        "network": CAIP2_SOLANA_DEVNET,
        "asset": usdc_mint,
        "decimals": decimals,
        "payTo": escrow_ata,
        "escrowOwner": escrow_owner,
        "amount": str(base_units),
        "amountUsdc": round(float(amount_usdc), 6),
        "amountGel": round(float(amount_gel), 2),
        "orderId": order_id,
        "cartId": cart_id,
        "cartHash": cart_hash,
        "memoFormat": "order_id|cart_hash|latest_audit_hash",
    }


def build_memo_text(order_id: str, cart_hash: str, latest_audit_hash: str = "genesis") -> str:
    memo = f"{order_id}|{cart_hash}|{latest_audit_hash}"
    if len(memo.encode("utf-8")) > 566:
        memo = f"{order_id}|{cart_hash}|{latest_audit_hash[:32]}"
    return memo


def _parse_local_signed_tx(
    tx_b64: str, expected_sig: str
) -> tuple[bool, str | None, dict[str, Any]]:
    """Decode & verify a signed solders Transaction when operating in local sim mode."""
    try:
        raw = base64.b64decode(tx_b64)
        tx = Transaction.from_bytes(raw)
        tx.verify_with_results()
    except Exception as exc:
        return False, f"invalid_solders_tx_signature:{exc}", {}

    sig_str = f"sim_{tx.signatures[0]}"
    sig_raw = str(tx.signatures[0])
    if expected_sig not in (sig_str, sig_raw):
        return False, "tx_signature_mismatch", {}

    msg = tx.message
    keys = [str(k) for k in msg.account_keys]
    found_transfer: dict[str, Any] | None = None
    found_memo: str | None = None

    for cix in msg.instructions:
        prog = keys[cix.program_id_index]
        data = bytes(cix.data)
        if prog == str(TOKEN_PROGRAM_ID) and len(data) == 10 and data[0] == 12:
            # TransferChecked: [12] + u64 amount + u8 decimals
            amt_raw, dec = struct.unpack("<QB", data[1:10])
            idxs = list(cix.accounts)
            found_transfer = {
                "source_ata": keys[idxs[0]],
                "mint": keys[idxs[1]],
                "dest_ata": keys[idxs[2]],
                "authority": keys[idxs[3]],
                "amount_raw": amt_raw,
                "decimals": dec,
            }
        elif prog == str(MEMO_PROGRAM_ID):
            found_memo = data.decode("utf-8", errors="replace")

    if not found_transfer:
        return False, "missing_spl_transfer_checked_instruction", {}
    if not found_memo:
        return False, "missing_spl_memo_instruction", {}

    return True, None, {"transfer": found_transfer, "memo": found_memo}


def _extract_onchain_transfer_and_memo(
    tx_json: dict[str, Any],
    expected_mint: str,
    expected_escrow_ata: str,
) -> tuple[dict[str, Any] | None, str | None]:
    meta = tx_json.get("meta") or {}
    msg = (tx_json.get("transaction") or {}).get("message") or {}
    ixs = msg.get("instructions") or []

    transfer_info: dict[str, Any] | None = None
    memo_text: str | None = None

    for ix in ixs:
        prog = ix.get("program") or ""
        prog_id = ix.get("programId") or ""
        parsed = ix.get("parsed")
        if (prog == "spl-token" or prog_id == str(TOKEN_PROGRAM_ID)) and isinstance(parsed, dict):
            ix_type = parsed.get("type")
            info = parsed.get("info") or {}
            if ix_type == "transferChecked":
                tok_amt = info.get("tokenAmount") or {}
                transfer_info = {
                    "source_ata": info.get("source"),
                    "mint": info.get("mint"),
                    "dest_ata": info.get("destination"),
                    "authority": info.get("authority"),
                    "amount_raw": int(tok_amt.get("amount") or 0),
                    "decimals": int(tok_amt.get("decimals") or 6),
                }
        elif prog == "spl-memo" or prog_id == str(MEMO_PROGRAM_ID):
            if isinstance(parsed, str):
                memo_text = parsed
            elif isinstance(parsed, dict) and "memo" in parsed:
                memo_text = str(parsed["memo"])

    # Fallback memo scan in logMessages if RPC returned unparsed memo
    if not memo_text:
        for line in meta.get("logMessages") or []:
            if "Memo (len " in line and "): " in line:
                memo_text = line.split("): ", 1)[1].strip().strip('"')
                break

    # Fallback balance delta check if inner/parsed structure differed
    if not transfer_info:
        post_bals = meta.get("postTokenBalances") or []
        pre_bals = meta.get("preTokenBalances") or []
        acct_keys = [
            k.get("pubkey") if isinstance(k, dict) else str(k)
            for k in (msg.get("accountKeys") or [])
        ]
        pre_map = {
            b.get("accountIndex"): int(((b.get("uiTokenAmount") or {}).get("amount")) or 0)
            for b in pre_bals
        }
        for b in post_bals:
            idx = b.get("accountIndex")
            if idx is not None and idx < len(acct_keys):
                pubkey_str = acct_keys[idx]
                if pubkey_str == expected_escrow_ata and b.get("mint") == expected_mint:
                    post_raw = int(((b.get("uiTokenAmount") or {}).get("amount")) or 0)
                    delta = post_raw - pre_map.get(idx, 0)
                    if delta > 0:
                        transfer_info = {
                            "mint": b.get("mint"),
                            "dest_ata": pubkey_str,
                            "amount_raw": delta,
                            "decimals": int(((b.get("uiTokenAmount") or {}).get("decimals")) or 6),
                        }
                        break

    return transfer_info, memo_text


class X402OnChainVerifier:
    """5-Step x402 V2 Solana Devnet Transaction Verifier (Merchant side)."""

    def __init__(self, rpc: SolanaDevnetRPCClient | None = None) -> None:
        self.rpc = rpc or SolanaDevnetRPCClient()
        self.consumed_tx_sigs: set[str] = set()

    async def verify_payment_signature(
        self,
        *,
        payment_signature_header: str,
        expected_order_id: str,
        expected_cart_hash: str,
        expected_mint: str,
        expected_escrow_ata: str,
        required_amount_raw: int,
    ) -> dict[str, Any]:
        steps: list[dict[str, Any]] = []
        try:
            sig_payload = decode_x402_header(payment_signature_header)
        except Exception:
            sig_payload = {"tx_sig": payment_signature_header.strip()}

        tx_sig = str(sig_payload.get("tx_sig") or sig_payload.get("signature") or "").strip()
        if not tx_sig:
            raise ValueError("x402_invalid_header: missing tx_sig in PAYMENT-SIGNATURE")

        # Step 1: Anti-replay check
        if tx_sig in self.consumed_tx_sigs:
            raise ValueError(f"x402_replay_attack: tx_sig '{tx_sig}' already used")
        steps.append({"step": 1, "name": "anti_replay", "ok": True, "tx_sig": tx_sig})

        is_on_chain = bool(sig_payload.get("on_chain", True)) and not tx_sig.startswith("sim_")

        transfer_info: dict[str, Any] | None = None
        memo_text: str | None = None

        if is_on_chain:
            # Step 2: Fetch & confirm on Solana Devnet RPC with err == null
            tx_json = await self.rpc.get_transaction(tx_sig)
            if not tx_json:
                raise ValueError(
                    f"x402_tx_not_found_on_devnet: '{tx_sig}' not confirmed on Solana Devnet"
                )
            meta = tx_json.get("meta") or {}
            if meta.get("err") is not None:
                raise ValueError(f"x402_tx_failed_on_chain: err={meta.get('err')}")
            steps.append(
                {
                    "step": 2,
                    "name": "rpc_confirmed_err_null",
                    "ok": True,
                    "slot": tx_json.get("slot"),
                }
            )
            transfer_info, memo_text = _extract_onchain_transfer_and_memo(
                tx_json, expected_mint, expected_escrow_ata
            )
        else:
            # Local signed solders transaction verification (for offline / 429 fallback)
            tx_b64 = str(sig_payload.get("tx_b64") or "")
            if not tx_b64:
                raise ValueError("x402_missing_signed_tx_b64_for_sim")
            ok_tx, err_tx, parsed = _parse_local_signed_tx(tx_b64, tx_sig)
            if not ok_tx:
                raise ValueError(err_tx or "x402_invalid_local_tx")
            steps.append({"step": 2, "name": "local_ed25519_tx_verified", "ok": True})
            transfer_info = parsed["transfer"]
            memo_text = parsed["memo"]

        # Step 3: Exact Devnet USDC mint verification
        if not transfer_info or transfer_info.get("mint") != expected_mint:
            raise ValueError(
                f"x402_fake_mint_mismatch: expected={expected_mint}, got={(transfer_info or {}).get('mint')}"
            )
        steps.append({"step": 3, "name": "mint_match", "ok": True, "mint": expected_mint})

        # Step 4: Exact Escrow ATA destination and amount >= required
        dest_ata = transfer_info.get("dest_ata")
        amt_raw = int(transfer_info.get("amount_raw") or 0)
        if dest_ata != expected_escrow_ata:
            raise ValueError(
                f"x402_wrong_escrow_ata: expected={expected_escrow_ata}, got={dest_ata}"
            )
        if amt_raw < required_amount_raw:
            raise ValueError(
                f"x402_insufficient_amount: got={amt_raw}, required={required_amount_raw}"
            )
        steps.append(
            {
                "step": 4,
                "name": "escrow_ata_and_amount",
                "ok": True,
                "dest_ata": dest_ata,
                "amount_raw": amt_raw,
                "required_raw": required_amount_raw,
            }
        )

        # Step 5: SPL Memo format `order_id|cart_hash|latest_audit_hash` check
        if not memo_text:
            raise ValueError("x402_missing_spl_memo")
        parts = memo_text.split("|")
        if len(parts) < 2 or parts[0] != expected_order_id or parts[1] != expected_cart_hash:
            raise ValueError(
                f"x402_memo_mismatch: expected '{expected_order_id}|{expected_cart_hash}|*', got '{memo_text}'"
            )
        steps.append(
            {
                "step": 5,
                "name": "spl_memo_order_cart_match",
                "ok": True,
                "memo": memo_text,
            }
        )

        # Consume signature only after all 5 checks pass
        self.consumed_tx_sigs.add(tx_sig)
        return {
            "verified": True,
            "on_chain": is_on_chain,
            "tx_sig": tx_sig,
            "explorer_url": explorer_tx_url(tx_sig) if is_on_chain else None,
            "memo": memo_text,
            "amount_raw": amt_raw,
            "steps": steps,
        }
