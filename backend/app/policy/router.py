from __future__ import annotations

from fastapi import APIRouter, Query

from app_contracts.schemas import (
    ApprovalRequest,
    ApprovalResult,
    AuditEntry,
    Decision,
    PaymentIntent,
)
from app.policy.orchestrator import orchestrator

contract_router = APIRouter(prefix="/api/policy", tags=["policy-contract"])


@contract_router.post("/evaluate", response_model=Decision)
async def contract_evaluate_intent(intent: PaymentIntent) -> Decision:
    return await orchestrator.evaluate_intent(intent)


@contract_router.post("/approve", response_model=ApprovalResult)
async def contract_approve_hitl(
    req: ApprovalRequest,
    decided_by: str = Query("family_member"),
) -> ApprovalResult:
    # The fingerprint is not a query parameter: above the mandate's auto-approve
    # limit the guard wants a proof it can verify (`req.approval_proof`), so
    # `?biometric_verified=true` can no longer approve someone else's purchase.
    return await orchestrator.decide_approval(req, decided_by=decided_by)


@contract_router.get("/audit", response_model=list[AuditEntry])
async def contract_get_audit(limit: int = Query(100, ge=1, le=500)) -> list[AuditEntry]:
    return await orchestrator.list_audit_entries(limit=limit)
