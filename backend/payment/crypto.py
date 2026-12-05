from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def canonical_json_bytes(payload: dict[str, Any]) -> bytes:
    cleaned = {k: v for k, v in payload.items() if k != "signature"}
    return json.dumps(
        cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def verify_ed25519_signature(
    public_key_b64: str, payload: dict[str, Any], signature_b64: str
) -> bool:
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        sig = base64.b64decode(signature_b64)
        pub.verify(sig, canonical_json_bytes(payload))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def compute_tbc_callback_hmac(secret: str, payment_id: str, status: str, result_code: str) -> str:
    msg = f"{payment_id}|{status}|{result_code}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
