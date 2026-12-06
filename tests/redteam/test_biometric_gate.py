"""Red-team: HITL approval above the auto-limit MUST prove the fingerprint.

The product promise is "fingerprint for big purchases". If the guard accepts a
plain approve call — or a `biometric_verified: true` the caller typed itself —
that promise is decorative: any caller with the URL (an agent, a curl, a
compromised UI) could release money.

This file locks the boundary at the *shape* of the boundary, so a future change
cannot quietly go back to trusting the caller:

* the decision request carries a proof, and has no boolean to set;
* the firewall verifies that proof before it issues a payment token;
* the orchestrator forwards the proof, and the contract endpoint has no query
  parameter that would let someone declare their own verification.
"""

from __future__ import annotations

import inspect

from guard.models import HITLDecisionRequest


def test_the_decision_request_carries_a_proof_not_a_flag() -> None:
    req = HITLDecisionRequest(approve=True)
    assert req.approval_proof == "", "must start with no proof"
    assert "biometric_verified" not in HITLDecisionRequest.model_fields, (
        "a boolean the caller sets is not evidence: the proof replaced it"
    )


def test_firewall_verifies_the_proof_above_the_auto_limit() -> None:
    from guard.firewall import GuardFirewall

    src = inspect.getsource(GuardFirewall.decide_hitl)
    assert "_verify_approval(" in src, (
        "decide_hitl must check a proof it can verify itself"
    )
    assert "req.biometric_verified" not in src, (
        "the caller's word must not decide a biometric gate"
    )
    assert "biometric_required_above_auto_limit" in src
    assert "per_order_auto_limit_gel" in src, (
        "the threshold must come from the mandate, not a constant"
    )
    assert src.index("_verify_approval(") < src.index("_issue_payment_token"), (
        "the biometric check must precede token issuance"
    )
    # The two proofs it accepts: the server's own HMAC proof, and a signature
    # from a phone the family enrolled.
    gate = inspect.getsource(GuardFirewall._verify_approval)
    assert "approval_proof.verify(" in gate
    assert "approver_not_enrolled" in gate
    assert "verify_device_signature(" in gate


def test_orchestrator_forwards_the_proof() -> None:
    from app.policy.orchestrator import PolicyOrchestrator

    src = inspect.getsource(PolicyOrchestrator.approve_hitl_and_execute)
    assert '"approval_proof": req.approval_proof' in src, (
        "the orchestrator must pass the proof through to guard; dropping it "
        "silently disables the gate"
    )
    assert '"biometric_verified": req.biometric_verified' not in src


def test_the_contract_endpoint_has_no_self_declared_verification() -> None:
    from app.policy import router

    params = inspect.signature(router.contract_approve_hitl).parameters
    assert "biometric_verified" not in params, (
        "a query parameter let any caller approve its own big purchase"
    )
    from app_contracts.schemas import ApprovalRequest

    assert "approval_proof" in ApprovalRequest.model_fields, (
        "the proof must travel in the body, where the guard can check it"
    )


def test_a_replayed_mini_app_session_cannot_approve(monkeypatch) -> None:
    """The fingerprint is reported through a webhook anyone can reach, so the
    statement it carries must be fresh: a captured initData from an hour ago
    must buy nothing."""
    import hashlib
    import hmac
    import json
    import time as _time
    from urllib.parse import urlencode

    from app.channels.telegram.bot import verify_telegram_init_data

    token = "123456:REPLAY_TEST_TOKEN"

    def signed(auth_date: int) -> str:
        params = {
            "auth_date": str(auth_date),
            "user": json.dumps({"id": 4242}, separators=(",", ":")),
        }
        check = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        params["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        return urlencode(params)

    now = int(_time.time())
    assert verify_telegram_init_data(signed(now - 30), token)["user"]["id"] == 4242
    assert verify_telegram_init_data(signed(now - 3600), token) is None, (
        "an hour-old initData was accepted: replay reopens the hole the proof closed"
    )
    assert verify_telegram_init_data(signed(now + 600), token) is None, (
        "a future-dated initData was accepted"
    )


def test_the_app_path_forwards_the_phone_signature() -> None:
    """`/api/policy/approve` is how a phone's approval becomes a payment. If it
    dropped the assertion on the way to the guard, the approval would be
    refused — which is the safe failure — but the app would look broken."""
    import inspect

    from app.policy.orchestrator import PolicyOrchestrator

    src = inspect.getsource(PolicyOrchestrator.decide_approval)
    assert "device_assertion=req.device_assertion" in src, (
        "the orchestrator must carry the phone's signature to the guard"
    )
