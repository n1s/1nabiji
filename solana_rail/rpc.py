from __future__ import annotations

import asyncio
import base64
import time
from typing import Any

import httpx
from solders.hash import Hash
from solders.pubkey import Pubkey


class SolanaRPCError(RuntimeError):
    pass


class SolanaDevnetRPCClient:
    """Async Solana Devnet JSON-RPC client with primary + fallback endpoints."""

    def __init__(
        self,
        rpc_url: str = "https://api.devnet.solana.com",
        fallback_url: str = "https://api.devnet.solana.com",
        commitment: str = "confirmed",
    ) -> None:
        urls = [u for u in [rpc_url, fallback_url, "https://api.devnet.solana.com"] if u]
        # Preserve order, deduplicate
        self.urls: list[str] = list(dict.fromkeys(urls))
        self.commitment = commitment
        self.active_url = self.urls[0]

    async def rpc_call(
        self,
        method: str,
        params: list[Any] | None = None,
        *,
        timeout: float = 15.0,
    ) -> Any:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params or [],
        }
        last_err: Exception | None = None
        async with httpx.AsyncClient(timeout=timeout) as client:
            for url in self.urls:
                for attempt in range(2):
                    try:
                        resp = await client.post(url, json=payload)
                        if resp.status_code == 429:
                            last_err = SolanaRPCError(f"RPC rate limited (429) on {url}")
                            await asyncio.sleep(0.4 * (attempt + 1))
                            continue
                        resp.raise_for_status()
                        data = resp.json()
                        if "error" in data and data["error"] is not None:
                            err_obj = data["error"]
                            msg = (
                                err_obj.get("message")
                                if isinstance(err_obj, dict)
                                else str(err_obj)
                            )
                            raise SolanaRPCError(f"{method} failed: {msg}")
                        self.active_url = url
                        return data.get("result")
                    except SolanaRPCError:
                        raise
                    except Exception as exc:
                        last_err = exc
                        await asyncio.sleep(0.25)
        raise SolanaRPCError(f"All Solana Devnet RPCs failed for {method}: {last_err}")

    async def get_health(self) -> dict[str, Any]:
        try:
            res = await self.rpc_call("getHealth", timeout=6.0)
            return {"ok": res == "ok", "status": str(res), "rpc_url": self.active_url}
        except Exception as exc:
            return {"ok": False, "status": str(exc), "rpc_url": self.active_url}

    async def get_balance_lamports(self, pubkey: Pubkey | str) -> int:
        res = await self.rpc_call(
            "getBalance",
            [str(pubkey), {"commitment": self.commitment}],
        )
        return int((res or {}).get("value") or 0)

    async def get_balance_sol(self, pubkey: Pubkey | str) -> float:
        return round(await self.get_balance_lamports(pubkey) / 1_000_000_000, 6)

    async def get_minimum_balance_for_rent_exemption(self, space: int) -> int:
        res = await self.rpc_call(
            "getMinimumBalanceForRentExemption",
            [space, {"commitment": self.commitment}],
        )
        return int(res)

    async def get_latest_blockhash(self) -> Hash:
        res = await self.rpc_call(
            "getLatestBlockhash",
            [{"commitment": self.commitment}],
        )
        bh_str = ((res or {}).get("value") or {}).get("blockhash")
        if not bh_str:
            raise SolanaRPCError("Failed to fetch recent blockhash")
        return Hash.from_string(bh_str)

    async def request_airdrop(self, pubkey: Pubkey | str, lamports: int = 1_000_000_000) -> str:
        sig = await self.rpc_call("requestAirdrop", [str(pubkey), lamports])
        await self.confirm_signature(str(sig), timeout_sec=25.0)
        return str(sig)

    async def send_and_confirm(
        self,
        raw_tx_bytes: bytes,
        *,
        timeout_sec: float = 25.0,
    ) -> tuple[str, int]:
        t0 = time.monotonic()
        tx_b64 = base64.b64encode(raw_tx_bytes).decode("ascii")
        sig = await self.rpc_call(
            "sendTransaction",
            [
                tx_b64,
                {
                    "encoding": "base64",
                    "skipPreflight": False,
                    "preflightCommitment": self.commitment,
                },
            ],
        )
        await self.confirm_signature(str(sig), timeout_sec=timeout_sec)
        confirm_ms = int((time.monotonic() - t0) * 1000)
        return str(sig), confirm_ms

    async def confirm_signature(self, sig: str, *, timeout_sec: float = 25.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            res = await self.rpc_call(
                "getSignatureStatuses",
                [[sig], {"searchTransactionHistory": True}],
            )
            statuses = (res or {}).get("value") or []
            st = statuses[0] if statuses else None
            if st is not None:
                if st.get("err") is not None:
                    raise SolanaRPCError(f"Transaction {sig} failed on-chain: {st['err']}")
                conf = st.get("confirmationStatus")
                if conf in ("confirmed", "finalized") or self.commitment == "processed":
                    return st
            await asyncio.sleep(0.35)
        raise SolanaRPCError(f"Confirmation timeout after {timeout_sec}s for {sig}")

    async def get_parsed_token_account(self, ata_pubkey: Pubkey | str) -> dict[str, Any]:
        res = await self.rpc_call(
            "getAccountInfo",
            [str(ata_pubkey), {"encoding": "jsonParsed", "commitment": self.commitment}],
        )
        val = (res or {}).get("value")
        if not val:
            return {
                "exists": False,
                "mint": None,
                "owner": None,
                "amount_raw": 0,
                "ui_amount": 0.0,
                "decimals": 6,
                "delegate": None,
                "delegated_amount_raw": 0,
                "delegated_ui_amount": 0.0,
            }
        info = (((val.get("data") or {}).get("parsed") or {}).get("info")) or {}
        tok_amt = info.get("tokenAmount") or {}
        del_amt = info.get("delegatedAmount") or {}
        decimals = int(tok_amt.get("decimals") or 6)
        raw_amt = int(tok_amt.get("amount") or 0)
        raw_del = int(del_amt.get("amount") or 0) if info.get("delegate") else 0
        return {
            "exists": True,
            "mint": info.get("mint"),
            "owner": info.get("owner"),
            "amount_raw": raw_amt,
            "ui_amount": round(raw_amt / (10**decimals), decimals),
            "decimals": decimals,
            "delegate": info.get("delegate"),
            "delegated_amount_raw": raw_del,
            "delegated_ui_amount": round(raw_del / (10**decimals), decimals),
        }

    async def get_multisig_info(self, multisig_pubkey: Pubkey | str) -> dict[str, Any]:
        res = await self.rpc_call(
            "getAccountInfo",
            [str(multisig_pubkey), {"encoding": "jsonParsed", "commitment": self.commitment}],
        )
        val = (res or {}).get("value")
        if not val:
            return {"exists": False, "is_initialized": False, "m": 0, "n": 0, "signers": []}
        info = (((val.get("data") or {}).get("parsed") or {}).get("info")) or {}
        return {
            "exists": True,
            "is_initialized": bool(info.get("isInitialized")),
            "m": int(info.get("numRequiredSigners") or 0),
            "n": int(info.get("numValidSigners") or 0),
            "signers": list(info.get("signers") or []),
        }

    async def get_transaction(self, sig: str) -> dict[str, Any] | None:
        return await self.rpc_call(
            "getTransaction",
            [
                sig,
                {
                    "encoding": "jsonParsed",
                    "commitment": self.commitment,
                    "maxSupportedTransactionVersion": 0,
                },
            ],
        )
