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


# --------------------------------------------------------------------------- #
# The daughter's phone, by itself
# --------------------------------------------------------------------------- #
# `APPROVAL_PROOF_SECRET` covers what the server verified on its own (Telegram's
# `initData`). A phone that holds its own key does not need to trust the server's
# account of anything: it signs the request, and the guard checks the signature
# against the public key enrolled for that phone. The private half lives in the
# Android Keystore behind the fingerprint and never leaves the device.

def approval_message(hitl_id: str, amount_gel: float, issued_at: int) -> bytes:
    """What the phone signs: one request, one amount, one moment."""
    return f"approval:{hitl_id}:{round(float(amount_gel), 2):.2f}:{int(issued_at)}".encode()


def verify_device_signature(
    public_key_b64: str, signature_b64: str, message: bytes
) -> tuple[bool, str | None]:
    """ECDSA P-256 / SHA-256, the curve Android's Keystore signs with."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec, utils

        key = serialization.load_der_public_key(base64.b64decode(public_key_b64))
        if not isinstance(key, ec.EllipticCurvePublicKey):
            return False, "approver_key_not_ec"
        signature = base64.b64decode(signature_b64)
        # Keystore emits DER; accept DER and fall back to raw r||s, because a
        # key that came from elsewhere may do either.
        try:
            key.verify(signature, message, ec.ECDSA(hashes.SHA256()))
            return True, None
        except InvalidSignature:
            if len(signature) != 64:
                return False, "approver_signature_invalid"
            r = int.from_bytes(signature[:32], "big")
            s_int = int.from_bytes(signature[32:], "big")
            try:
                key.verify(
                    utils.encode_dss_signature(r, s_int), message, ec.ECDSA(hashes.SHA256())
                )
                return True, None
            except InvalidSignature:
                return False, "approver_signature_invalid"
    except Exception as exc:  # noqa: BLE001 - a broken key is a refusal, not a crash
        return False, f"approver_key_unreadable:{exc}"
