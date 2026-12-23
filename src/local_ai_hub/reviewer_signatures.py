"""Verify domain-specific decisions using server-configured Ed25519 reviewers.

Callers own their signed payload, approval scope and freshness checks. This
module never treats a caller-provided public key or actor label as authority.
"""
from __future__ import annotations

import base64
import hashlib
from typing import Any


def authenticate_reviewer_signature(
    *,
    payload: bytes,
    reviewer_id: str,
    signature_text: Any,
    reviewer_public_keys: Any,
) -> dict[str, str]:
    if type(reviewer_public_keys) is not dict or type(reviewer_id) is not str:
        raise ValueError("reviewer authentication is required")
    key_text = reviewer_public_keys.get(reviewer_id)
    if type(key_text) is not str or type(signature_text) is not str:
        raise ValueError("reviewer authentication is unavailable")

    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise ValueError("reviewer signature verification requires cryptography") from exc

    try:
        public_key = base64.b64decode(key_text, validate=True)
        signature = base64.b64decode(signature_text, validate=True)
        if type(payload) is not bytes or len(public_key) != 32 or len(signature) != 64:
            raise ValueError("invalid Ed25519 payload, key or signature")
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, payload)
    except (TypeError, ValueError, InvalidSignature) as exc:
        raise ValueError("reviewer authentication failed") from exc
    return {
        "scheme": "ed25519",
        "reviewer_id": reviewer_id,
        "public_key": key_text,
        "public_key_sha256": hashlib.sha256(public_key).hexdigest(),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "signature_sha256": hashlib.sha256(signature).hexdigest(),
        "signature": signature_text,
    }
