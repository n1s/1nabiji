from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


def canonical_json_bytes(payload: dict[str, Any], exclude_fields: tuple[str, ...] = ("signature",)) -> bytes:
    cleaned = {k: v for k, v in payload.items() if k not in exclude_fields}
    return json.dumps(
        cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def public_key_to_b64(pub: Ed25519PublicKey) -> str:
    raw = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return base64.b64encode(raw).decode("ascii")


def private_key_to_b64(priv: Ed25519PrivateKey) -> str:
    raw = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return base64.b64encode(raw).decode("ascii")


def load_or_create_ed25519_keypair(key_file: Path) -> tuple[Ed25519PrivateKey, Ed25519PublicKey]:
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.exists():
        data = json.loads(key_file.read_text(encoding="utf-8"))
        priv_raw = base64.b64decode(data["private_key_b64"])
        priv = Ed25519PrivateKey.from_private_bytes(priv_raw)
        return priv, priv.public_key()

    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    key_file.write_text(
        json.dumps(
            {
                "algorithm": "Ed25519",
                "private_key_b64": private_key_to_b64(priv),
                "public_key_b64": public_key_to_b64(pub),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return priv, pub


def sign_payload_ed25519(
    priv: Ed25519PrivateKey,
    payload: dict[str, Any],
    exclude_fields: tuple[str, ...] = ("signature",),
) -> str:
    msg = canonical_json_bytes(payload, exclude_fields=exclude_fields)
    sig = priv.sign(msg)
    return base64.b64encode(sig).decode("ascii")


def verify_payload_ed25519(
    public_key_b64: str,
    payload: dict[str, Any],
    signature_b64: str,
    exclude_fields: tuple[str, ...] = ("signature",),
) -> bool:
    if not public_key_b64 or not signature_b64:
        return False
    try:
        pub_raw = base64.b64decode(public_key_b64)
        sig_raw = base64.b64decode(signature_b64)
        pub = Ed25519PublicKey.from_public_bytes(pub_raw)
        msg = canonical_json_bytes(payload, exclude_fields=exclude_fields)
        pub.verify(sig_raw, msg)
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False
