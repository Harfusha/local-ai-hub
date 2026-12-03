"""Installation-scoped, independently signed learning promotion approvals."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from .reviewer_signatures import authenticate_reviewer_signature

if TYPE_CHECKING:
    from .agent_learning import ImprovementCandidate

_DOMAIN = "local-ai-hub.learning-promotion.v1"
_RECEIPT_FIELDS = frozenset({
    "domain", "action", "store_scope", "candidate_id", "baseline_version",
    "candidate_version", "candidate_sha256", "reviewer_id", "issued_at",
    "expires_at", "signature",
})


def learning_promotion_signing_payload(
    candidate: ImprovementCandidate,
    *,
    store_path: str | os.PathLike[str],
    reviewer_id: str,
    issued_at: int,
    expires_at: int,
) -> bytes:
    """Return the exact UTF-8 JSON to sign with the reviewer's external key.

    Parse these bytes as JSON and add a base64 ``signature`` field to form the
    ``approval_receipt`` accepted by the learning promotion endpoint. The snapshot
    must be the current approved candidate read from this installation's store.
    """
    from .agent_learning import CandidateStatus, ImprovementCandidate

    if not isinstance(candidate, ImprovementCandidate) or candidate.status is not CandidateStatus.APPROVED:
        raise ValueError("learning promotion approval requires an approved candidate snapshot")
    if type(reviewer_id) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", reviewer_id):
        raise ValueError("learning promotion reviewer_id must be canonical")
    if (type(issued_at) is not int or type(expires_at) is not int
            or not 0 <= issued_at < expires_at):
        raise ValueError("learning approval times must be ordered nonnegative Unix seconds")

    canonical_path = os.path.normcase(str(Path(store_path).resolve()))
    snapshot = json.dumps(candidate.to_dict(), sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    payload = {
        "domain": _DOMAIN,
        "action": "promote",
        "store_scope": hashlib.sha256(canonical_path.encode("utf-8")).hexdigest(),
        "candidate_id": candidate.candidate_id,
        "baseline_version": candidate.baseline_version,
        "candidate_version": candidate.candidate_version,
        "candidate_sha256": hashlib.sha256(snapshot).hexdigest(),
        "reviewer_id": reviewer_id,
        "issued_at": issued_at,
        "expires_at": expires_at,
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


class LearningPromotionVerifier:
    """Verify current candidate/scope/time binding before accepting a signature."""

    def __init__(
        self,
        store_path: str | os.PathLike[str],
        reviewer_public_keys: Mapping[str, str],
    ) -> None:
        self.store_path = Path(store_path).resolve()
        self.reviewer_public_keys = dict(reviewer_public_keys)

    def __call__(
        self,
        candidate: ImprovementCandidate,
        receipt: Mapping[str, Any],
    ) -> str | None:
        if not isinstance(receipt, Mapping) or set(receipt) != _RECEIPT_FIELDS:
            return None
        try:
            payload = learning_promotion_signing_payload(
                candidate,
                store_path=self.store_path,
                reviewer_id=receipt["reviewer_id"],
                issued_at=receipt["issued_at"],
                expires_at=receipt["expires_at"],
            )
            expected = json.loads(payload)
            if any(type(receipt[key]) is not type(value) or receipt[key] != value
                   for key, value in expected.items()):
                return None
            if not receipt["issued_at"] <= time.time() < receipt["expires_at"]:
                return None
            authentication = authenticate_reviewer_signature(
                payload=payload,
                reviewer_id=receipt["reviewer_id"],
                signature_text=receipt["signature"],
                reviewer_public_keys=self.reviewer_public_keys,
            )
        except (TypeError, ValueError, OSError):
            return None
        return authentication["reviewer_id"]
