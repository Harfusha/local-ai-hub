"""Compare independently generated teacher proposals without approving labels."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from .training_teacher import validate_teacher_proposal


def _digest(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def compare_teacher_proposals(
    primary: Mapping[str, Any], secondary: Mapping[str, Any], *, source_text: str | None = None,
) -> dict[str, Any]:
    """Compare two valid, independently identified proposals for the same input.

    The caller must obtain each proposal through its own authorized resource
    admission. Distinct model names are necessary, but do not establish that
    admission or prove statistical independence. No result grants approval.
    """
    receipt = {"version": "teacher-independent-review-v1", "status": "invalid",
               "human_approved": False, "reasons": [], "proposal_sha256": []}
    if not isinstance(primary, Mapping) or not isinstance(secondary, Mapping):
        receipt["reasons"] = ["proposal_not_object"]
        return receipt
    try:
        receipt["proposal_sha256"] = [_digest(dict(primary)), _digest(dict(secondary))]
    except (TypeError, ValueError):
        receipt["reasons"] = ["proposal_not_finite_json"]
        return receipt
    validations = [validate_teacher_proposal(p, source_text=source_text) for p in (primary, secondary)]
    if not all(v.verified for v in validations):
        receipt["reasons"] = ["proposal_validation_failed"]
        return receipt
    first, second = (v.proposal for v in validations)
    if any(first[key] != second[key] for key in ("example_id", "task", "input", "raw_output")):
        receipt["reasons"] = ["proposal_binding_mismatch"]
        return receipt
    if first["teacher"]["model"].strip().casefold() == second["teacher"]["model"].strip().casefold():
        receipt["reasons"] = ["distinct_teacher_required"]
        return receipt
    task = first["task"]
    if task == "embedding":
        agrees = all(set(first["label"][key]) == set(second["label"][key])
                     for key in ("positive_ids", "negative_ids"))
    elif task == "preprocessing":
        agrees = first["label"] == second["label"] and first["ideal_output"] == second["ideal_output"]
    else:
        agrees = first["label"] == second["label"]
    receipt["status"] = "agreement" if agrees else "disagreement"
    receipt["reasons"] = [] if agrees else ["independent_labels_differ"]
    return receipt
