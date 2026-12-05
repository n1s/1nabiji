from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from solana_rail.service import SolanaFamilyWalletService

service = SolanaFamilyWalletService()
router = APIRouter(prefix="/solana", tags=["solana-devnet"])


class BootstrapFundRequest(BaseModel):
    amount_usdc: float = Field(default=50.0, gt=0, le=10000)


class ApproveDelegateRequest(BaseModel):
    amount_usdc: float = Field(default=15.0, gt=0, le=10000)


@router.get("/health")
async def solana_health() -> dict[str, Any]:
    return await service.health()


@router.get("/wallet/status")
async def wallet_status() -> dict[str, Any]:
    return await service.get_wallet_status()


@router.get("/delegate/check")
async def delegate_check(required_usdc: float = 1.0) -> dict[str, Any]:
    return await service.delegate_view().check_allowance(required_usdc)


@router.post("/devnet/bootstrap")
async def devnet_bootstrap(req: BootstrapFundRequest) -> dict[str, Any]:
    try:
        return await service.bootstrap_and_fund(amount_usdc=req.amount_usdc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/wallet/approve")
async def approve_delegate(req: ApproveDelegateRequest) -> dict[str, Any]:
    try:
        return await service.approve_delegate(amount_usdc=req.amount_usdc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/wallet/revoke")
async def revoke_delegate() -> dict[str, Any]:
    return await service.revoke_delegate()


@router.get("/escrow/target")
async def escrow_target() -> dict[str, str | None]:
    return service.delegate_view().get_escrow_target()

