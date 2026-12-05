"""Red-team: HITL approval above the auto-limit MUST require biometrics.

The product promise is "fingerprint for big purchases". If guard accepts a
plain approve call, that promise is decorative — any caller with the URL (an
agent, a curl, a compromised UI) could release money. This test locks the
boundary at the guard layer, not the UI.
"""

from __future__ import annotations

import pytest

from guard.models import HITLDecisionRequest


def test_hitl_decision_request_has_biometric_field() -> None:
    req = HITLDecisionRequest(approve=True)
    assert req.biometric_verified is False, "must default to NOT verified"
    assert HITLDecisionRequest(approve=True, biometric_verified=True).biometric_verified


def test_firewall_enforces_biometric_above_auto_limit() -> None:
    """Static guard: the check must exist in the firewall, above the payment
    token issue, and reference the mandate's auto limit."""
    import inspect

    from guard.firewall import GuardFirewall

    src = inspect.getsource(GuardFirewall.decide_hitl)
    assert "biometric_required_above_auto_limit" in src, (
        "decide_hitl must block above-limit approvals without biometrics"
    )
    assert "per_order_auto_limit_gel" in src, (
        "the threshold must come from the mandate, not a constant"
    )
    # The gate must run before a payment token is issued.
    assert src.index("biometric_required_above_auto_limit") < src.index(
        "_issue_payment_token"
    ), "biometric check must precede token issuance"


def test_orchestrator_forwards_biometric_flag() -> None:
    import inspect

    from app.policy.orchestrator import PolicyOrchestrator

    src = inspect.getsource(PolicyOrchestrator.approve_hitl_and_execute)
    assert '"biometric_verified": req.biometric_verified' in src, (
        "the orchestrator must pass the verified flag through to guard; "
        "dropping it silently disables the gate"
    )
