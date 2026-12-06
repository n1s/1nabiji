"""A fingerprint, made checkable.

The guard cannot see a phone's fingerprint reader, so it must not take anyone's
word for one. What it *can* check is this: a short-lived proof, bound to one HITL
request and to its amount, signed with a secret that lives on the server side
only. Whoever verified the assertion — today the Telegram webhook, which checks
`initData` against the bot token — issues the proof; the guard verifies it and
issues the payment token. A bare `biometric_verified: true` from a caller buys
nothing, because a caller can type `true`.

Without `APPROVAL_PROOF_SECRET` nothing can be issued or verified, and nothing
above a mandate's auto-approve limit can be approved. That is the safe way round.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

#: How long a proof may sit between the fingerprint and the decision.
TTL_SEC = 300


def _secret() -> bytes:
    return (os.getenv("APPROVAL_PROOF_SECRET", "") or "").encode("utf-8")


def configured() -> bool:
    """Whether this deployment can prove a verification at all."""
    return len(_secret()) >= 16


def _sign(payload: bytes) -> str:
    return hmac.new(_secret(), payload, hashlib.sha256).hexdigest()


def issue(
    hitl_id: str, amount_gel: float | None = None, *, issuer: str, now: float | None = None
) -> str:
    """Mint a proof for one request. Called only after the assertion was checked.

    An issuer that does not know the amount (the Telegram webhook) binds the
    proof to the request alone; the request already fixes its own amount.
    """
    if not configured():
        raise RuntimeError("APPROVAL_PROOF_SECRET is not set")
    body: dict[str, object] = {
        "hitl_id": hitl_id,
        "issuer": issuer,
        "issued_at": int(time.time() if now is None else now),
    }
    if amount_gel is not None:
        body["amount_gel"] = round(float(amount_gel), 2)
    payload = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return f"{base64.urlsafe_b64encode(payload).decode('ascii')}.{_sign(payload)}"


def verify(
    proof: str,
    *,
    hitl_id: str,
    amount_gel: float | None = None,
    now: float | None = None,
) -> tuple[bool, str | None]:
    """Whether `proof` is a real proof for this request, and why not if it is not."""
    if not configured():
        return False, "approval_proof_unavailable"
    if not proof or "." not in proof:
        return False, "approval_proof_missing"
    encoded, signature = proof.rsplit(".", 1)
    try:
        payload = base64.urlsafe_b64decode(encoded.encode("ascii"))
    except Exception:
        return False, "approval_proof_malformed"
    if not hmac.compare_digest(_sign(payload), signature):
        return False, "approval_proof_invalid_signature"
    try:
        body = json.loads(payload)
    except Exception:
        return False, "approval_proof_malformed"
    if str(body.get("hitl_id") or "") != hitl_id:
        return False, "approval_proof_wrong_request"
    if amount_gel is not None and "amount_gel" in body:
        if abs(float(body["amount_gel"]) - round(float(amount_gel), 2)) > 0.01:
            return False, "approval_proof_wrong_amount"
    issued_at = int(body.get("issued_at") or 0)
    if int(time.time() if now is None else now) - issued_at > TTL_SEC:
        return False, "approval_proof_expired"
    return True, None
