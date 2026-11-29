"""Bounded append-only problem reports embedded in the existing task checkpoint.

A report is an observation, not a verified finding. Its resolution is a
projection of fresh, canonically validated receipts, never an agent-set flag.
"""
from __future__ import annotations

import math
import base64
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .verified_execution import _canonical

PROBLEM_STATE_KEY = "_verified_execution_problems"
PROBLEM_REPORT_KEY = "execution_problem_report"
PROBLEM_DISPOSITION_KEY = "execution_problem_disposition"
MAX_DISPOSITIONS = 16
MAX_PROBLEMS = 64


def _normalize_report(raw: Any, criteria: Sequence[str]) -> dict[str, Any]:
    if type(raw) is not dict or set(raw) - {"id", "title", "criterion", "blocking", "evidence_ids", "resolution_criterion", "require_distinct_owner", "share_repository"}:
        raise ValueError("invalid execution problem report")
    problem_id = _canonical(raw.get("id"), "problem id", 80)
    title = _canonical(raw.get("title"), "problem title", 240)
    criterion = raw.get("criterion", "")
    if type(criterion) is not str or (criterion and criterion not in criteria):
        raise ValueError("problem criterion must refer to a current acceptance criterion")
    blocking = raw.get("blocking", True)
    if type(blocking) is not bool or (blocking and not criterion):
        raise ValueError("blocking problems require an acceptance criterion")
    resolution = raw.get("resolution_criterion", "")
    if ("resolution_criterion" in raw and
            (type(resolution) is not str or not resolution or not criterion
             or resolution == criterion or resolution not in criteria)):
        raise ValueError("resolution criterion must be a distinct current acceptance criterion")
    distinct_owner = raw.get("require_distinct_owner", False)
    if type(distinct_owner) is not bool or (distinct_owner and not resolution):
        raise ValueError("distinct owner confirmation requires a resolution criterion")
    share = raw.get("share_repository", False)
    if type(share) is not bool:
        raise ValueError("share_repository must be a boolean")
    evidence_ids = raw.get("evidence_ids", [])
    if type(evidence_ids) is not list or len(evidence_ids) > 8:
        raise ValueError("problem evidence references must be a bounded list")
    for evidence_id in evidence_ids:
        _canonical(evidence_id, "reported evidence reference", 160)
    if len(set(evidence_ids)) != len(evidence_ids):
        raise ValueError("duplicate problem evidence reference")
    return {
        "id": problem_id, "title": title, "criterion": criterion,
        "blocking": blocking, "evidence_ids": list(evidence_ids),
        **({"resolution_criterion": resolution} if resolution else {}),
        **({"require_distinct_owner": True} if distinct_owner else {}),
        **({"share_repository": True} if share else {}),
    }


def problem_confirmation_dependencies(raw: Any) -> dict[str, list[str]]:
    """Derive ordering edges from the immutable server-managed problem registry."""
    result: dict[str, list[str]] = {}
    for record in _validated_records(raw).values():
        report = record["report"]
        resolution = report.get("resolution_criterion")
        if resolution and report["blocking"]:
            predecessors = result.setdefault(resolution, [])
            if report["criterion"] not in predecessors:
                predecessors.append(report["criterion"])
    return {criterion: sorted(dependencies) for criterion, dependencies in sorted(result.items())}


def validate_resolution_order(
    report: Any, config: Mapping[str, Any], existing: Any = None,
) -> None:
    """Reject cycles across declared dependencies and problem confirmation edges."""
    if type(report) is not dict or "resolution_criterion" not in report:
        return
    primary = report.get("criterion")
    resolution = report["resolution_criterion"]
    if type(primary) is not str or type(resolution) is not str:
        raise ValueError("invalid resolution criterion")
    units = config.get("units", {})
    dependencies: dict[str, set[str]] = {
        name: set(metadata.get("depends_on", [])) for name, metadata in units.items()
    }
    for name, predecessors in problem_confirmation_dependencies(existing if existing is not None else {}).items():
        dependencies.setdefault(name, set()).update(predecessors)
    pending = [primary]
    visited: set[str] = set()
    while pending:
        current = pending.pop()
        if current == resolution:
            raise ValueError("resolution criterion cannot be a prerequisite of the primary criterion")
        if current not in visited:
            visited.add(current)
            pending.extend(dependencies.get(current, set()))


def record_problem(
    existing: Any,
    report: Any,
    *,
    criteria: Sequence[str],
    receipt_ids: Mapping[str, str],
    reporter: str,
    now: float,
) -> dict[str, Any]:
    """Append a report; duplicate IDs are idempotent only for identical reports."""
    normalized = _normalize_report(report, criteria)
    records = _validated_records(existing)
    problem_id = normalized["id"]
    prior = records.get(problem_id)
    if prior is not None:
        if prior["report"] != normalized:
            raise ValueError("problem id already used for a different report")
        return records
    if len(records) >= MAX_PROBLEMS:
        raise ValueError("problem registry is full; split the work without discarding reports")
    records[problem_id] = {
        "report": normalized,
        "reported_at": float(now),
        "reporter": _canonical(reporter, "reporter", 200),
        "baseline_receipt_id": receipt_ids.get(normalized["criterion"], ""),
    }
    return records


def record_disposition(
    existing: Any, decision: Any, *, task_id: str, repository_id: str,
    reviewer_public_keys: Any, now: float,
) -> dict[str, Any]:
    """Append an independently signed review decision without waiving evidence."""
    records = _validated_records(existing)
    required = {"id", "decision_id", "action", "reason", "reviewer_id", "signature"}
    if type(decision) is dict and {"reviewer_id", "signature"} - set(decision):
        raise ValueError("reviewer authentication is required")
    if type(decision) is not dict or set(decision) != required:
        raise ValueError("invalid execution problem disposition")
    problem_id = _canonical(decision["id"], "problem id", 80)
    decision_id = _canonical(decision["decision_id"], "decision id", 80)
    action = decision["action"]
    if action not in ("defer", "reject", "resume", "publish"):
        raise ValueError("invalid execution problem disposition action")
    reason = _canonical(decision["reason"], "disposition reason", 1000)
    reviewer_id = _canonical(decision["reviewer_id"], "reviewer id", 128)
    record = records.get(problem_id)
    if record is None:
        raise ValueError("execution problem not found")
    if reviewer_id == record["reporter"]:
        raise ValueError("problem disposition requires an independent reviewer")
    authentication = authenticate_problem_disposition(
        task_id=task_id, repository_id=repository_id, decision=decision,
        reviewer_public_keys=reviewer_public_keys,
    )
    history = list(record.get("dispositions", []))
    for entry in history:
        if entry["decision_id"] == decision_id:
            if (entry["action"], entry["reason"], entry["actor"], entry["authentication"]) != (
                action, reason, reviewer_id, authentication,
            ):
                raise ValueError("disposition id already used for another decision")
            return records
    if len(history) >= MAX_DISPOSITIONS:
        raise ValueError("execution problem disposition history is full")
    history.append({"decision_id": decision_id, "action": action, "reason": reason,
                    "actor": reviewer_id, "observed_at": float(now),
                    "authentication": authentication})
    records[problem_id] = {**record, "dispositions": history}
    return _validated_records(records)


def disposition_signing_payload(*, task_id: str, repository_id: str, decision: Any) -> bytes:
    """Canonical Ed25519 payload; binds reviewer decisions to one task and repo."""
    if type(decision) is not dict or set(decision) != {
        "id", "decision_id", "action", "reason", "reviewer_id",
    }:
        raise ValueError("invalid disposition signing fields")
    normalized = {
        "domain": "local-ai-hub.execution-problem-disposition.v1",
        "task_id": _canonical(task_id, "task id", 200),
        "repository_id": (_canonical(repository_id, "repository id", 200)
                          if repository_id else ""),
        "problem_id": _canonical(decision["id"], "problem id", 80),
        "decision_id": _canonical(decision["decision_id"], "decision id", 80),
        "action": decision["action"],
        "reason": _canonical(decision["reason"], "disposition reason", 1000),
        "reviewer_id": _canonical(decision["reviewer_id"], "reviewer id", 128),
    }
    if normalized["action"] not in ("defer", "reject", "resume", "publish"):
        raise ValueError("invalid execution problem disposition action")
    return json.dumps(normalized, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def authenticate_problem_disposition(
    *, task_id: str, repository_id: str, decision: Any, reviewer_public_keys: Any,
) -> dict[str, str]:
    if type(decision) is not dict or type(reviewer_public_keys) is not dict:
        raise ValueError("reviewer authentication is required")
    reviewer_id = _canonical(decision.get("reviewer_id"), "reviewer id", 128)
    key_text = reviewer_public_keys.get(reviewer_id)
    signature_text = decision.get("signature")
    if type(key_text) is not str or type(signature_text) is not str:
        raise ValueError("reviewer authentication is unavailable")
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        public_key = base64.b64decode(key_text, validate=True)
        signature = base64.b64decode(signature_text, validate=True)
        payload = disposition_signing_payload(
            task_id=task_id, repository_id=repository_id,
            decision={key: decision[key] for key in (
                "id", "decision_id", "action", "reason", "reviewer_id",
            )},
        )
        if len(public_key) != 32 or len(signature) != 64:
            raise ValueError("invalid Ed25519 key or signature size")
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, payload)
    except (KeyError, TypeError, ValueError, InvalidSignature) as exc:
        raise ValueError("reviewer authentication failed") from exc
    return {
        "scheme": "ed25519", "reviewer_id": reviewer_id,
        "task_id": _canonical(task_id, "task id", 200),
        "repository_id": (_canonical(repository_id, "repository id", 200)
                          if repository_id else ""),
        "public_key": key_text,
        "public_key_sha256": hashlib.sha256(public_key).hexdigest(),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "signature_sha256": hashlib.sha256(signature).hexdigest(),
        "signature": signature_text,
    }


def _validated_records(raw: Any) -> dict[str, Any]:
    if type(raw) is not dict or len(raw) > MAX_PROBLEMS:
        raise ValueError("invalid persisted execution problem registry")
    for problem_id, record in raw.items():
        if (type(record) is not dict or not {"report", "reported_at", "reporter", "baseline_receipt_id"}.issubset(record)
                or set(record) - {"report", "reported_at", "reporter", "baseline_receipt_id",
                                  "dispositions", "historical_dispositions"}):
            raise ValueError("invalid persisted execution problem")
        report = record["report"]
        criterion = report.get("criterion", "") if type(report) is dict else ""
        resolution = report.get("resolution_criterion", "") if type(report) is dict else ""
        normalized = _normalize_report(report, tuple(c for c in (criterion, resolution) if c))
        if problem_id != normalized["id"] or report != normalized:
            raise ValueError("invalid persisted execution problem identity")
        observed = record["reported_at"]
        if type(observed) not in (int, float) or not math.isfinite(observed) or observed < 0:
            raise ValueError("invalid persisted problem time")
        _canonical(record["reporter"], "reporter", 200)
        baseline = record["baseline_receipt_id"]
        if type(baseline) is not str or "\x00" in baseline:
            raise ValueError("invalid persisted problem baseline")
        history = record.get("dispositions", [])
        if type(history) is not list or len(history) > MAX_DISPOSITIONS:
            raise ValueError("invalid persisted problem disposition history")
        ids: set[str] = set()
        last_time = observed
        for entry in history:
            if type(entry) is not dict or set(entry) != {
                "decision_id", "action", "reason", "actor", "observed_at", "authentication",
            }:
                raise ValueError("invalid persisted problem disposition")
            decision_id = _canonical(entry["decision_id"], "decision id", 80)
            _canonical(entry["reason"], "disposition reason", 1000)
            actor = _canonical(entry["actor"], "disposition owner", 200)
            auth = entry["authentication"]
            if (type(auth) is not dict or set(auth) != {
                    "scheme", "reviewer_id", "task_id", "repository_id", "public_key",
                    "public_key_sha256", "payload_sha256", "signature_sha256", "signature",
                } or auth.get("scheme") != "ed25519" or auth.get("reviewer_id") != actor
                    or any(type(auth.get(key)) is not str or not re.fullmatch(r"[0-9a-f]{64}", auth[key])
                           for key in ("public_key_sha256", "payload_sha256", "signature_sha256"))
                    or type(auth.get("public_key")) is not str
                    or type(auth.get("task_id")) is not str
                    or type(auth.get("repository_id")) is not str):
                raise ValueError("invalid persisted reviewer authentication")
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

            try:
                public_key = base64.b64decode(auth["public_key"], validate=True)
                signature = base64.b64decode(auth["signature"], validate=True)
                payload = disposition_signing_payload(
                    task_id=auth["task_id"], repository_id=auth["repository_id"],
                    decision={"id": problem_id, "decision_id": decision_id,
                              "action": entry["action"], "reason": entry["reason"],
                              "reviewer_id": actor},
                )
                if (len(public_key) != 32 or len(signature) != 64
                        or hashlib.sha256(public_key).hexdigest() != auth["public_key_sha256"]
                        or hashlib.sha256(payload).hexdigest() != auth["payload_sha256"]
                        or hashlib.sha256(signature).hexdigest() != auth["signature_sha256"]):
                    raise ValueError("invalid signature size")
                Ed25519PublicKey.from_public_bytes(public_key).verify(signature, payload)
            except (ValueError, TypeError, InvalidSignature) as exc:
                raise ValueError("invalid persisted reviewer authentication") from exc
            timestamp = entry["observed_at"]
            if (decision_id in ids or entry["action"] not in ("defer", "reject", "resume", "publish")
                    or actor == record["reporter"]
                    or type(timestamp) not in (int, float) or not math.isfinite(timestamp)
                    or timestamp < last_time):
                raise ValueError("invalid persisted problem disposition sequence")
            ids.add(decision_id)
            last_time = timestamp
        historical = record.get("historical_dispositions", [])
        if (type(historical) is not list or len(historical) > MAX_DISPOSITIONS
                or any(type(item) is not dict or set(item) != {"status", "entry"}
                       or item["status"] != "unverified" or type(item["entry"]) is not dict
                       for item in historical)):
            raise ValueError("invalid archived execution problem history")
    return dict(raw)


def project_problems(
    raw: Any,
    *,
    satisfied: Sequence[str],
    receipts: Mapping[str, Any],
    current_owner: str = "",
) -> dict[str, Any]:
    """Resolve only via a new, fresh receipt and optional separate confirmation.

    A later stale or failed receipt reopens the report automatically. Reported
    evidence references are unverified leads; they never satisfy the gate.
    """
    records = _validated_records(raw)
    valid = set(satisfied)
    open_count = blocking = resolved = 0
    deferred = rejected = pending_rejection = 0
    disposition_preview: list[dict[str, Any]] = []
    blocking_criteria: set[str] = set()
    handoff_criteria: set[str] = set()
    preview: list[dict[str, Any]] = []
    for record in records.values():
        report = record["report"]
        criterion = report["criterion"]
        receipt = receipts.get(criterion) if criterion in valid else None
        receipt_id = getattr(receipt, "receipt_id", "")
        observation = getattr(receipt, "observed_at", 0.0)
        primary_closed = bool(
            receipt is not None and receipt_id
            and receipt_id != record["baseline_receipt_id"]
            and observation >= record["reported_at"]
        )
        resolution = report.get("resolution_criterion", "")
        confirmation = receipts.get(resolution) if resolution in valid else None
        confirmation_id = getattr(confirmation, "receipt_id", "")
        primary_evidence = getattr(receipt, "evidence_id", "")
        confirmation_evidence = getattr(confirmation, "evidence_id", "")
        confirmed = not resolution or bool(
            confirmation is not None and confirmation_id and confirmation_id != receipt_id
            and primary_evidence and confirmation_evidence and confirmation_evidence != primary_evidence
            and getattr(confirmation, "observed_at", 0.0) >= max(observation, record["reported_at"])
        )
        distinct_owner = report.get("require_distinct_owner", False)
        repair_owner = getattr(receipt, "owner", "")
        review_owner = getattr(confirmation, "owner", "")
        owner_confirmed = not distinct_owner or bool(
            repair_owner and review_owner and review_owner != repair_owner
        )
        closed = primary_closed and confirmed and owner_confirmed
        needs_handoff = bool(primary_closed and distinct_owner and not closed
                             and current_owner and current_owner == repair_owner)
        history = record.get("dispositions", [])
        decision = next((entry for entry in reversed(history) if entry["action"] != "publish"), None)
        disposition = decision["action"] if decision else "resume"
        if disposition == "defer" and not closed:
            deferred += 1
        rejection_proof = confirmation if resolution else receipt
        rejection_verified = bool(
            decision and disposition == "reject" and closed
            and getattr(rejection_proof, "owner", "") == decision["actor"]
            and getattr(rejection_proof, "observed_at", 0.0) >= decision["observed_at"]
        )
        if disposition == "reject":
            if rejection_verified:
                rejected += 1
            else:
                pending_rejection += 1
        if decision and len(disposition_preview) < 12:
            disposition_preview.append({"id": report["id"], **decision,
                                        "verified": rejection_verified})
        if closed:
            resolved += 1
        else:
            open_count += 1
            blocking += int(report["blocking"])
            if report["blocking"]:
                # Do not block a freshly verified primary while waiting for its
                # confirmation, which may itself depend on the primary.
                blocking_criteria.add(criterion if not primary_closed else resolution)
                if needs_handoff:
                    handoff_criteria.add(resolution)
            if len(preview) < 12:
                preview.append({"id": report["id"], "title": report["title"],
                                "criterion": criterion, "blocking": report["blocking"],
                                **({"disposition": disposition} if decision else {}),
                                **({"resolution_criterion": resolution,
                                    "resolution_status": ("awaiting_primary" if not primary_closed else
                                                          "awaiting_distinct_owner" if needs_handoff or (confirmed and not owner_confirmed) else
                                                          "awaiting_confirmation")}
                                   if resolution else {}),
                                **({"require_distinct_owner": True} if distinct_owner else {})})
    return {
        "total": len(records), "open": open_count, "resolved": resolved,
        "blocking_open": blocking, "blocking_criteria": sorted(blocking_criteria),
        **({"owner_handoff_criteria": sorted(handoff_criteria)} if handoff_criteria else {}),
        "open_preview": preview,
        "preview_truncated": open_count > len(preview),
        **({"deferred_open": deferred, "rejected_verified": rejected,
            "rejection_pending_evidence": pending_rejection,
            "dispositions_preview": disposition_preview} if disposition_preview else {}),
    }
