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


class MultisigReleaseRequest(BaseModel):
    order_id: str = Field(..., min_length=1)
    amount_usdc: float = Field(..., gt=0, le=10000)
    signer_roles: list[str] | None = None
    latest_audit_hash: str = "genesis"


class MultisigDisputeRefundRequest(BaseModel):
    order_id: str = Field(..., min_length=1)
    refund_id: str = Field(default="dispute_1")
    amount_usdc: float = Field(..., gt=0, le=10000)
    signer_roles: list[str] | None = None
    latest_audit_hash: str = "genesis"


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


@router.post("/escrow/multisig/init")
async def init_multisig_escrow() -> dict[str, Any]:
    try:
        return await service.init_multisig_escrow()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/escrow/release")
async def release_multisig_escrow(req: MultisigReleaseRequest) -> dict[str, Any]:
    try:
        return await service.execute_multisig_release(
            amount_usdc=req.amount_usdc,
            order_id=req.order_id,
            latest_audit_hash=req.latest_audit_hash,
            signer_roles=req.signer_roles,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/escrow/dispute-refund")
async def dispute_refund_multisig_escrow(req: MultisigDisputeRefundRequest) -> dict[str, Any]:
    try:
        return await service.execute_escrow_refund(
            amount_usdc=req.amount_usdc,
            order_id=req.order_id,
            refund_id=req.refund_id,
            latest_audit_hash=req.latest_audit_hash,
            signer_roles=req.signer_roles,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


