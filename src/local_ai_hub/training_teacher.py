"""Strict deterministic validation for locally proposed training labels.

Teacher output stays a proposal. Validation can mark it structurally and
source-grounding verified, but never turns it into a human-approved label.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
import math
from typing import Any, Callable, Iterable, Literal, Mapping


TEACHER_VALIDATOR_VERSION = "teacher-validation-v1"


TeacherStatus = Literal["proposed", "verified", "abstained"]


@dataclass(frozen=True)
class TeacherValidation:
    status: TeacherStatus
    proposal: Mapping[str, Any]
    errors: tuple[str, ...] = ()
    human_approved: bool = False
    reviewer_id: str | None = None
    review_reason: str | None = None

    @property
    def verified(self) -> bool:
        return self.status == "verified"


@dataclass(frozen=True)
class TeacherRepairResult:
    validation: TeacherValidation
    attempts: tuple[TeacherValidation, ...]

    @property
    def verified(self) -> bool:
        return self.validation.verified


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _normalized_text(value: str) -> str:
    return " ".join(value.casefold().split())


def _object(value: Any, keys: set[str], path: str, errors: list[str]) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        errors.append(f"{path} must be an object")
        return None
    if set(value) != keys:
        errors.append(f"{path} fields must be exactly {', '.join(sorted(keys))}")
        return None
    return value


def _validate_evidence(value: Any, source_text: str | None, errors: list[str]) -> None:
    if not isinstance(value, list):
        errors.append("evidence must be an array")
        return
    for index, item in enumerate(value):
        if not isinstance(item, dict) or set(item) != {"start", "end", "quote"}:
            errors.append(f"evidence[{index}] fields must be start, end, quote")
            continue
        start, end, quote = item["start"], item["end"], item["quote"]
        if type(start) is not int or type(end) is not int or start < 0 or end <= start or not _is_text(quote):
            errors.append(f"evidence[{index}] has invalid offsets or quote")
            continue
        if source_text is not None and (end > len(source_text) or source_text[start:end] != quote):
            errors.append(f"evidence[{index}] does not match the supplied source")


def validate_teacher_proposal(proposal: Mapping[str, Any], *, source_text: str | None = None) -> TeacherValidation:
    """Validate one strict task-specific proposal without mutating its input.

    `source_text` is the authoritative text for offset grounding. If omitted,
    proposals with evidence cannot be promoted to verified.
    """
    try:
        frozen_copy = deepcopy(dict(proposal))
    except (TypeError, ValueError):
        return TeacherValidation("abstained", {}, ("proposal must be a copyable object",))
    errors: list[str] = []
    top = _object(frozen_copy, {
        "schema_version", "example_id", "task", "input", "raw_output", "ideal_output",
        "label", "reason", "confidence", "teacher", "evidence",
    }, "proposal", errors)
    if top is None:
        return TeacherValidation("abstained", frozen_copy, tuple(errors))

    if type(top["schema_version"]) is not int or top["schema_version"] != 1:
        errors.append("schema_version must equal 1")
    if not _is_text(top["example_id"]) or len(top["example_id"]) > 160:
        errors.append("example_id must be non-empty and at most 160 characters")
    if not _is_text(top["reason"]) or len(top["reason"]) > 2000:
        errors.append("reason must be non-empty and at most 2000 characters")
    confidence = top["confidence"]
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
        errors.append("confidence must be a finite number in [0, 1]")
    teacher = _object(top["teacher"], {"model", "revision"}, "teacher", errors)
    if teacher is not None and (not _is_text(teacher["model"]) or not _is_text(teacher["revision"])):
        errors.append("teacher model and revision must be non-empty")

    task = top["task"]
    inputs = top["input"]
    label = top["label"]
    if task == "decision":
        decision_input = _object(inputs, {"request", "options", "contract_version"}, "input", errors)
        decision_label = _object(label, {"selected", "abstain"}, "label", errors)
        if decision_input is not None:
            options = decision_input["options"]
            if not _is_text(decision_input["request"]) or not _is_text(decision_input["contract_version"]):
                errors.append("decision request and contract_version must be non-empty")
            if not isinstance(options, list) or not options or any(not _is_text(item) for item in options) or len(set(options)) != len(options):
                errors.append("decision options must be a non-empty unique string array")
        if decision_label is not None and decision_input is not None:
            if type(decision_label["abstain"]) is not bool:
                errors.append("decision abstain must be boolean")
            selected = decision_label["selected"]
            if decision_label["abstain"]:
                if selected is not None:
                    errors.append("abstaining decision must have selected=null")
            elif (not isinstance(decision_input["options"], list) or not isinstance(selected, str)
                  or selected not in decision_input["options"]):
                errors.append("decision label must select one supplied legal option")
    elif task == "embedding":
        embedding_input = _object(inputs, {"query", "candidate_ids", "candidate_texts", "contract_version"}, "input", errors)
        embedding_label = _object(label, {"positive_ids", "negative_ids"}, "label", errors)
        if embedding_input is not None:
            ids, texts = embedding_input["candidate_ids"], embedding_input["candidate_texts"]
            if not _is_text(embedding_input["query"]) or not _is_text(embedding_input["contract_version"]):
                errors.append("embedding query and contract_version must be non-empty")
            if (not isinstance(ids, list) or not ids or any(not _is_text(item) for item in ids)
                    or len(set(ids)) != len(ids) or not isinstance(texts, list) or len(texts) != len(ids)
                    or any(not _is_text(item) for item in texts)):
                errors.append("embedding candidates need aligned unique ids and non-empty texts")
            elif len({_normalized_text(item) for item in texts}) != len(texts):
                errors.append("embedding candidate texts must be unique after normalization")
        if embedding_label is not None and embedding_input is not None:
            positive, negative = embedding_label["positive_ids"], embedding_label["negative_ids"]
            if (not isinstance(positive, list) or not isinstance(negative, list) or not positive
                    or not negative
                    or any(not isinstance(item, str) for item in [*positive, *negative])
                    or len(set(positive)) != len(positive) or len(set(negative)) != len(negative)
                    or set(positive) & set(negative)):
                errors.append("embedding labels need unique positive and negative ids in disjoint non-empty sets")
            elif (not isinstance(embedding_input["candidate_ids"], list)
                  or any(not _is_text(item) for item in embedding_input["candidate_ids"])
                  or not set(positive + negative) <= set(embedding_input["candidate_ids"])):
                errors.append("embedding labels reference unavailable candidates")
    elif task == "preprocessing":
        preprocess_input = _object(inputs, {"source", "contract_version"}, "input", errors)
        if preprocess_input is not None and (not _is_text(preprocess_input["source"]) or not _is_text(preprocess_input["contract_version"])):
            errors.append("preprocessing source and contract_version must be non-empty")
        elif preprocess_input is not None and source_text is not None and preprocess_input["source"] != source_text:
            errors.append("source_text must equal the supplied preprocessing source")
        if not isinstance(label, dict):
            errors.append("preprocessing label must be a structured object")
        if preprocess_input is not None and isinstance(preprocess_input["contract_version"], str):
            from .teacher_file_card_contract import validate_file_card_proposal

            errors.extend(validate_file_card_proposal(
                preprocess_input["contract_version"], top["ideal_output"], label, top["evidence"], source_text,
            ))
    else:
        errors.append("task must be decision, embedding, or preprocessing")

    if not isinstance(top["evidence"], list):
        errors.append("evidence must be an array")
    else:
        if task == "preprocessing" and not top["evidence"]:
            errors.append("preprocessing labels require source evidence")
        if source_text is None and top["evidence"]:
            errors.append("source_text is required to verify evidence offsets")
        _validate_evidence(top["evidence"], source_text, errors)

    # Ensure the full record is persistable and contains no NaN/Infinity values.
    try:
        json.dumps(frozen_copy, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        errors.append("proposal must contain finite JSON values")
    return TeacherValidation("abstained" if errors else "verified", frozen_copy, tuple(errors))


def validate_with_repair(
    proposal: Mapping[str, Any],
    *,
    repair: Callable[[Mapping[str, Any], tuple[str, ...], int], Mapping[str, Any]],
    source_text: str | None = None,
    max_repairs: int = 2,
) -> TeacherRepairResult:
    """Run bounded response repair while preserving input and teacher identity.

    Repair callback receives the last proposal, deterministic validation errors,
    and 1-based repair number. Every response is revalidated. This helper never
    approves a label; human review remains a separate explicit transition.
    """
    if not callable(repair):
        raise ValueError("repair must be callable")
    if type(max_repairs) is not int or not 0 <= max_repairs <= 3:
        raise ValueError("max_repairs must be an integer from 0 through 3")
    current = validate_teacher_proposal(proposal, source_text=source_text)
    original = deepcopy(dict(current.proposal))
    attempts = [current]
    immutable_keys = ("example_id", "task", "input", "raw_output", "teacher")
    for repair_number in range(1, max_repairs + 1):
        if current.verified:
            break
        try:
            candidate = repair(deepcopy(dict(current.proposal)), current.errors, repair_number)
        except Exception as exc:
            current = TeacherValidation(
                "abstained", deepcopy(dict(current.proposal)),
                (f"repair attempt {repair_number} failed: {type(exc).__name__}",),
            )
            attempts.append(current)
            break
        if not isinstance(candidate, Mapping):
            current = TeacherValidation(
                "abstained", deepcopy(dict(current.proposal)),
                (f"repair attempt {repair_number} did not return an object",),
            )
            attempts.append(current)
            break
        try:
            candidate_copy = deepcopy(dict(candidate))
        except (TypeError, ValueError):
            current = TeacherValidation(
                "abstained", deepcopy(dict(current.proposal)),
                (f"repair attempt {repair_number} did not return a copyable object",),
            )
            attempts.append(current)
            break
        changed = [key for key in immutable_keys if candidate_copy.get(key) != original.get(key)]
        if changed:
            current = TeacherValidation(
                "abstained", candidate_copy,
                (f"repair attempt {repair_number} changed immutable identity fields: {', '.join(changed)}",),
            )
            attempts.append(current)
            break
        current = validate_teacher_proposal(candidate_copy, source_text=source_text)
        attempts.append(current)
    return TeacherRepairResult(current, tuple(attempts))


def record_human_review(validation: TeacherValidation, *, reviewer_id: str, approved: bool, reason: str) -> TeacherValidation:
    """Attach an explicit human decision; teacher verification alone is insufficient."""
    if not validation.verified:
        raise ValueError("only deterministically verified proposals can be reviewed")
    if not _is_text(reviewer_id) or not _is_text(reason) or type(approved) is not bool:
        raise ValueError("review requires reviewer_id, boolean approved, and reason")
    return TeacherValidation(
        status="verified" if approved else "abstained", proposal=validation.proposal,
        errors=() if approved else ("human reviewer rejected proposal",),
        human_approved=approved, reviewer_id=reviewer_id, review_reason=reason,
    )


def select_teacher_candidates(
    candidates: Iterable[Mapping[str, Any]],
    *,
    limit: int,
    already_labeled_ids: Iterable[str] = (),
    max_per_group: int = 1,
) -> tuple[str, ...]:
    """Select a bounded, privacy-safe batch using metadata only.

    Rows must identify explicitly authorized, safe, unduplicated candidates.
    Selection reads only IDs, grouping and decision signals; it never examines
    or returns input text. Uncertainty, abstention, disagreement and observed
    correction or error signals raise priority. Stable class balancing and a
    per-group cap keep one label or source group from filling the batch.
    Invalid or unsafe rows are skipped.
    """
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("limit must be an integer from 1 through 1000")
    if type(max_per_group) is not int or not 1 <= max_per_group <= 1000:
        raise ValueError("max_per_group must be an integer from 1 through 1000")
    if isinstance(already_labeled_ids, (str, bytes)):
        raise ValueError("already_labeled_ids must be an iterable of IDs, not one string")
    try:
        labeled = set(already_labeled_ids)
    except TypeError as exc:
        raise ValueError("already_labeled_ids must be an iterable of IDs") from exc
    if any(not _selection_key(item, 160) for item in labeled):
        raise ValueError("already_labeled_ids must contain non-empty strings")
    try:
        rows = list(candidates)
    except TypeError as exc:
        raise ValueError("candidates must be iterable") from exc
    id_counts: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        candidate_id = row.get("candidate_id")
        if _selection_key(candidate_id, 160):
            id_counts[candidate_id] = id_counts.get(candidate_id, 0) + 1

    ranked: list[tuple[str, str, str, float]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        candidate_id = row.get("candidate_id")
        group_id = row.get("group_id")
        task_type = row.get("task_type")
        if (not _selection_key(candidate_id, 160) or id_counts.get(candidate_id) != 1
                or candidate_id in labeled or not _selection_key(group_id, 256)
                or not _selection_key(task_type, 128)):
            continue
        if (row.get("authorized") is not True or row.get("safe") is not True
                or row.get("duplicate") is not False or row.get("stage") != "candidate"
                or row.get("labeled") is True or row.get("label_status") not in (None, "pending", "unlabeled")
                or row.get("human_label") is not None or row.get("approved_label") is not None):
            continue

        confidence = row.get("confidence", 0.5)
        disagreement = row.get("disagreement_score", 0.0)
        if (isinstance(confidence, bool) or not isinstance(confidence, (int, float))
                or not math.isfinite(confidence) or not 0 <= confidence <= 1
                or isinstance(disagreement, bool) or not isinstance(disagreement, (int, float))
                or not math.isfinite(disagreement) or not 0 <= disagreement <= 1):
            continue
        abstained = row.get("abstained", False)
        corrected = row.get("user_corrected", False)
        errored = row.get("observed_error", False)
        if any(type(value) is not bool for value in (abstained, corrected, errored)):
            continue
        uncertainty = 1.0 if abstained else 1.0 - float(confidence)
        correction_signal = 1.0 if corrected or errored else 0.0
        value = 0.4 * uncertainty + 0.35 * float(disagreement) + 0.25 * correction_signal
        predicted_label = row.get("predicted_label")
        if predicted_label is not None and not _selection_key(predicted_label, 128):
            continue
        balance_key = f"{task_type}\0{predicted_label or '<unknown>'}"
        ranked.append((candidate_id, group_id, balance_key, value))

    selected: list[str] = []
    group_counts: dict[str, int] = {}
    class_counts: dict[str, int] = {}
    pending = list(ranked)
    while pending and len(selected) < limit:
        eligible = [row for row in pending if group_counts.get(row[1], 0) < max_per_group]
        if not eligible:
            break
        candidate_id, group_id, balance_key, _ = min(
            eligible,
            key=lambda row: (-(row[3] + 0.15 / (1 + class_counts.get(row[2], 0))), -row[3], row[0]),
        )
        selected.append(candidate_id)
        group_counts[group_id] = group_counts.get(group_id, 0) + 1
        class_counts[balance_key] = class_counts.get(balance_key, 0) + 1
        pending = [row for row in pending if row[0] != candidate_id]
    return tuple(selected)


def _selection_key(value: Any, maximum: int) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= maximum and value == value.strip()
            and all(ord(char) >= 32 and ord(char) != 127 for char in value))
