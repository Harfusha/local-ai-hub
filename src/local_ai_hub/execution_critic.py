"""Server-owned, task-bound independent critic result state."""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from .verified_execution import _canonical

CRITIC_REVIEW_STATE_KEY = "_verified_execution_critic_review"
_STATUSES = frozenset({"complete", "unavailable", "identity_unverified", "degraded"})


def normalize_critic_review(raw: Any, *, task_id: str) -> dict[str, Any]:
    required = {
        "version", "review_id", "task_id", "session_id", "status", "reviewer_identity",
        "identity_verified", "repository_revision", "mutation_generation",
        "contract_revision", "observed_at", "reason", "findings",
    }
    if not isinstance(raw, Mapping) or set(raw) != required:
        raise ValueError("invalid server critic review")
    if raw["version"] != 1 or raw["status"] not in _STATUSES:
        raise ValueError("invalid server critic review version or status")
    review_id = _canonical(raw["review_id"], "critic review id", 80)
    normalized_task = _canonical(raw["task_id"], "critic task id", 200)
    if normalized_task != _canonical(task_id, "task id", 200):
        raise ValueError("critic review task binding mismatch")
    session_id = raw["session_id"]
    if type(session_id) is not str or len(session_id) > 200 or "\x00" in session_id:
        raise ValueError("invalid critic review session id")
    identity = raw["reviewer_identity"]
    if type(identity) is not str or len(identity) > 240 or "\x00" in identity:
        raise ValueError("invalid critic reviewer identity")
    identity_verified = raw["identity_verified"]
    if type(identity_verified) is not bool:
        raise ValueError("critic identity verification must be boolean")
    if raw["status"] == "complete" and (not identity_verified or not identity or not session_id):
        raise ValueError("complete critic review requires verified identity and session binding")
    revision = _canonical(raw["repository_revision"], "critic repository revision", 200)
    generation = raw["mutation_generation"]
    contract_revision = raw["contract_revision"]
    observed_at = raw["observed_at"]
    if type(generation) is not int or generation < 0:
        raise ValueError("invalid critic mutation generation")
    if type(contract_revision) is not int or contract_revision < 1:
        raise ValueError("invalid critic contract revision")
    if type(observed_at) not in (int, float) or not math.isfinite(observed_at) or observed_at <= 0:
        raise ValueError("invalid critic observation time")
    reason = raw["reason"]
    if type(reason) is not str or len(reason) > 800 or "\x00" in reason:
        raise ValueError("invalid critic status reason")
    findings = raw["findings"]
    if type(findings) is not list or len(findings) > 12:
        raise ValueError("critic findings must be a bounded list")
    normalized_findings = []
    for finding in findings:
        if not isinstance(finding, Mapping) or set(finding) != {"claim", "criterion", "evidence_ids", "paths"}:
            raise ValueError("invalid critic finding")
        claim = _canonical(finding["claim"], "critic finding claim", 400)
        criterion = finding["criterion"]
        if (type(criterion) is not str or len(criterion) > 512 or "\x00" in criterion
                or criterion != criterion.strip()):
            raise ValueError("invalid critic finding criterion")
        evidence_ids = finding["evidence_ids"]
        paths = finding["paths"]
        if (type(evidence_ids) is not list or not evidence_ids or len(evidence_ids) > 8
                or type(paths) is not list or not paths or len(paths) > 8):
            raise ValueError("critic findings require bounded evidence and source paths")
        normalized_findings.append({
            "claim": claim,
            "criterion": criterion,
            "evidence_ids": [_canonical(item, "critic evidence id", 200) for item in evidence_ids],
            "paths": [_canonical(item, "critic source path", 400) for item in paths],
        })
    if raw["status"] == "unavailable" and (not reason or normalized_findings):
        raise ValueError("unavailable critic review requires a reason and no findings")
    return {
        "version": 1, "review_id": review_id, "task_id": normalized_task, "session_id": session_id,
        "status": raw["status"], "reviewer_identity": identity,
        "identity_verified": identity_verified, "repository_revision": revision,
        "mutation_generation": generation, "contract_revision": contract_revision,
        "observed_at": float(observed_at), "reason": reason, "findings": normalized_findings,
    }


def project_critic_review(
    raw: Any, *, task_id: str, repository_revision: str,
    mutation_generation: int, contract_revision: int,
) -> dict[str, Any]:
    review = normalize_critic_review(raw, task_id=task_id)
    if (review["repository_revision"] != repository_revision
            or review["mutation_generation"] != mutation_generation
            or review["contract_revision"] != contract_revision):
        return {**review, "status": "stale", "identity_verified": False,
                "reason": "task, repository, or graph revision changed after critic review"}
    return review


def critic_review_gate(required: bool, review: Any) -> tuple[bool, str]:
    if not required:
        return True, ""
    if (isinstance(review, dict) and review.get("status") == "complete"
            and review.get("identity_verified") is True):
        return True, ""
    if (isinstance(review, dict) and review.get("status") == "invalid"
            and isinstance(review.get("reason"), str) and review["reason"]):
        return False, f"required independent critic review is invalid: {review['reason'][:800]}"
    return False, "required independent critic review is missing, stale, or identity-unverified"
