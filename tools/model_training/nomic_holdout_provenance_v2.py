"""Structural-only validation for Nomic holdout provenance v2.

This module checks shape, pins, lineage and lexical separation. It cannot
authenticate custody, signatures, split completeness or promotion eligibility.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import re
import unicodedata
from typing import Any, Callable

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[^\x00-\x1f\x7f]{1,128}\Z")
_SCOPES = ("train", "prior_eval", "tuning")
_RECEIPT_KEYS = {"schema", "dataset_sha256", "manifest_sha256", "candidate_roster",
                 "prior_inventory", "freeze", "exposure"}
_ROW_KEYS = {"id", "kind", "group_id", "source_family", "source_sha256", "query_family", "text"}


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _require_sha(value: Any, label: str) -> str:
    if type(value) is not str or _SHA.fullmatch(value) is None:
        raise ValueError(f"{label} must be lowercase SHA256")
    return value


def _identifier(value: Any, label: str) -> str:
    if type(value) is not str or _ID.fullmatch(value) is None or not value.strip():
        raise ValueError(f"{label} invalid")
    return value


def _timestamp(value: Any, label: str) -> str:
    if (type(value) is not str or re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value) is None):
        raise ValueError(f"{label} must be UTC Z")
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise ValueError(f"{label} invalid") from None
    return value


def _normalize(text: str) -> str:
    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    for prefix in ("search_query:", "search_document:"):
        if normalized == prefix:
            return ""
        if normalized.startswith(prefix + " "):
            return normalized[len(prefix) + 1:]
    return normalized


@dataclass
class _Lineage:
    source_group: dict[str, str] = field(default_factory=dict)
    source_hash: dict[str, str] = field(default_factory=dict)
    query_group: dict[str, str] = field(default_factory=dict)
    normalized_lineage: dict[str, tuple[str, str]] = field(default_factory=dict)


def _row_roster(rows: Any, label: str, lineage: _Lineage) -> tuple[list[dict[str, Any]], list[str]]:
    if type(rows) is not list or not rows or len(rows) > 10_000:
        raise ValueError(f"{label} roster unavailable or outside bounds")
    by_id: dict[str, dict[str, Any]] = {}
    texts = []
    source_group, source_hash = lineage.source_group, lineage.source_hash
    query_group, normalized_lineage = lineage.query_group, lineage.normalized_lineage
    total_bytes = 0
    for row in rows:
        if type(row) is not dict or set(row) != _ROW_KEYS:
            raise ValueError(f"{label} row schema invalid")
        row_id = _identifier(row["id"], f"{label} row id")
        kind = row["kind"]
        if kind not in ("document", "query"):
            raise ValueError(f"{label} row kind invalid")
        group = _identifier(row["group_id"], f"{label} group id")
        family = _identifier(row["source_family"], f"{label} source family")
        source_hash_value = _require_sha(row["source_sha256"], f"{label} source hash")
        query_family = row["query_family"]
        if kind == "query":
            query_family = _identifier(query_family, f"{label} query family")
            if query_family in query_group and query_group[query_family] != group:
                raise ValueError(f"{label} query lineage maps to multiple groups")
            query_group[query_family] = group
        elif query_family is not None:
            raise ValueError(f"{label} document query family must be null")
        text = row["text"]
        if type(text) is not str or not text.strip() or "\x00" in text or len(text) > 32_768:
            raise ValueError(f"{label} text invalid or outside bounds")
        total_bytes += len(text.encode("utf-8"))
        if total_bytes > 100_000_000:
            raise ValueError(f"{label} roster exceeds text budget")
        normalized = _normalize(text)
        metadata = {"id": row_id, "kind": kind, "group_id": group,
                    "source_family": family, "source_sha256": source_hash_value,
                    "query_family": query_family, "text_sha256": hashlib.sha256(text.encode()).hexdigest()}
        if row_id in by_id:
            raise ValueError(f"{label} duplicate row identity")
        by_id[row_id] = metadata
        if family in source_group and source_group[family] != group:
            raise ValueError(f"{label} source lineage maps to multiple groups")
        source_group[family] = group
        if source_hash_value in source_hash and source_hash[source_hash_value] != family:
            raise ValueError(f"{label} source hash maps to multiple lineages")
        source_hash[source_hash_value] = family
        if normalized in normalized_lineage and normalized_lineage[normalized] != (family, group):
            raise ValueError(f"{label} normalized text lineage conflicts")
        normalized_lineage[normalized] = (family, group)
        texts.append(text)
    return [by_id[key] for key in sorted(by_id)], texts


def _shingles(text: str) -> set[str]:
    return {text[i:i + 4] for i in range(max(0, len(text) - 3))}


def _check_overlap(candidate_texts: list[str], prior_texts: list[str]) -> None:
    left = {_normalize(text) for text in candidate_texts}
    right = {_normalize(text) for text in prior_texts}
    if "" in left or "" in right or left & right:
        raise ValueError("exact normalized text overlap")
    if sum(map(len, left)) + sum(map(len, right)) > 2_000_000:
        raise ValueError("text overlap input budget exceeded")
    work = 0
    shingles_by_text = {}
    shingle_budget = 0
    for text in left | right:
        shingles = _shingles(text)
        shingle_budget += len(shingles)
        if shingle_budget > 10_000_000:
            raise ValueError("text overlap shingle budget exceeded")
        shingles_by_text[text] = shingles
    for first_text in left:
        first = shingles_by_text[first_text]
        for second_text in right:
            work += 1
            if work > 250_000:
                raise ValueError("text overlap comparison budget exceeded")
            second = shingles_by_text[second_text]
            if not first or not second or min(len(first), len(second)) / max(len(first), len(second)) < 0.8:
                continue
            intersection = len(first & second)
            if intersection / (len(first) + len(second) - intersection) >= 0.8:
                raise ValueError("near-duplicate text overlap")


def verify_nomic_holdout_provenance_v2(*, receipt: dict[str, Any], candidate_rows: list[dict[str, Any]],
                                       prior_rosters: dict[str, list[dict[str, Any]]],
                                       expected: dict[str, Any], measurement: dict[str, Any],
                                       verify_external: Callable[..., Any] | None) -> dict[str, Any]:
    """Check structural bindings only; never authenticate provenance or promote a cohort."""
    result = {"status": "STRUCTURAL_CHECK_ONLY", "provenance_authenticated": False,
              "held_out": False, "promotion_eligible": False}
    if type(receipt) is not dict or set(receipt) != _RECEIPT_KEYS or receipt.get("schema") != "nomic_holdout_split_provenance.v2":
        raise ValueError("receipt schema invalid")
    if type(expected) is not dict or set(expected) != {
            "dataset_sha256", "manifest_sha256", "prior_inventory", "freeze_signer", "exposure_signer"}:
        raise ValueError("independent expected pin schema invalid")
    dataset_sha = _require_sha(receipt["dataset_sha256"], "dataset_sha256")
    manifest_sha = _require_sha(receipt["manifest_sha256"], "manifest_sha256")
    _require_sha(expected.get("dataset_sha256"), "expected dataset_sha256")
    _require_sha(expected.get("manifest_sha256"), "expected manifest_sha256")
    candidate, candidate_texts = _row_roster(candidate_rows, "candidate", _Lineage())
    if (type(receipt["candidate_roster"]) is not dict
            or type(receipt["candidate_roster"].get("count")) is not int
            or receipt["candidate_roster"] != {"count": len(candidate), "sha256": _digest(candidate)}):
        raise ValueError("candidate roster digest mismatch")
    if type(prior_rosters) is not dict or set(prior_rosters) != set(_SCOPES):
        raise ValueError("prior scope inventory incomplete")
    if type(receipt["prior_inventory"]) is not dict or set(receipt["prior_inventory"]) != set(_SCOPES):
        raise ValueError("receipt prior inventory incomplete")
    all_prior_metadata = {}
    prior_texts = []
    # Historical scopes share lineage even when their local row IDs differ.
    prior_lineage = _Lineage()
    for scope in _SCOPES:
        rows, texts = _row_roster(prior_rosters[scope], f"prior {scope}", prior_lineage)
        inventory = receipt["prior_inventory"][scope]
        if (type(inventory) is not dict or set(inventory) != {"count", "sha256"}
                or type(inventory["count"]) is not int):
            raise ValueError("prior inventory entry invalid")
        if inventory != {"count": len(rows), "sha256": _digest(rows)}:
            raise ValueError("prior inventory digest mismatch")
        for row in rows:
            prior = all_prior_metadata.get(row["id"])
            if prior is not None and prior != row:
                raise ValueError("historic prior identity conflicts")
            all_prior_metadata[row["id"]] = row
        prior_texts.extend(texts)
    expected_inventory = expected["prior_inventory"]
    if (type(expected_inventory) is not dict or set(expected_inventory) != set(_SCOPES)
            or any(type(entry) is not dict or type(entry.get("count")) is not int
                   for entry in expected_inventory.values())):
        raise ValueError("independent prior inventory invalid")
    if (dataset_sha != expected["dataset_sha256"] or manifest_sha != expected["manifest_sha256"]
            or receipt["prior_inventory"] != expected_inventory):
        raise ValueError("receipt differs from independently supplied expected pins")
    candidate_groups = {row["group_id"] for row in candidate}
    candidate_families = {row["source_family"] for row in candidate}
    candidate_hashes = {row["source_sha256"] for row in candidate}
    candidate_query_families = {row["query_family"] for row in candidate if row["query_family"] is not None}
    for row in all_prior_metadata.values():
        if (row["group_id"] in candidate_groups or row["source_family"] in candidate_families
                or row["source_sha256"] in candidate_hashes
                or (row["query_family"] is not None and row["query_family"] in candidate_query_families)):
            raise ValueError("candidate lineage overlaps prior inventory")
    _check_overlap(candidate_texts, prior_texts)

    freeze, exposure = receipt["freeze"], receipt["exposure"]
    if type(freeze) is not dict or set(freeze) != {"signer", "timestamp", "statement_sha256", "evidence"}:
        raise ValueError("freeze statement reference invalid")
    if type(exposure) is not dict or set(exposure) != {"signer", "timestamp", "statement_sha256", "evidence"}:
        raise ValueError("exposure statement reference invalid")
    freeze_signer = _identifier(freeze["signer"], "freeze signer")
    exposure_signer = _identifier(exposure["signer"], "exposure signer")
    if freeze_signer == exposure_signer or freeze_signer != expected.get("freeze_signer") or exposure_signer != expected.get("exposure_signer"):
        raise ValueError("independent signer identities invalid")
    freeze_time = _timestamp(freeze["timestamp"], "freeze timestamp")
    exposure_time = _timestamp(exposure["timestamp"], "exposure timestamp")
    if datetime.fromisoformat(freeze_time) >= datetime.fromisoformat(exposure_time):
        raise ValueError("freeze must precede first exposure")
    _require_sha(freeze["statement_sha256"], "freeze statement hash")
    _require_sha(exposure["statement_sha256"], "exposure statement hash")
    freeze_statement = {"kind": "freeze", "timestamp": freeze_time,
                        "statement": {"schema": receipt["schema"], "dataset_sha256": dataset_sha,
                                      "manifest_sha256": manifest_sha,
                                      "candidate_roster": receipt["candidate_roster"],
                                      "prior_inventory": receipt["prior_inventory"]}}
    exposure_statement = {"kind": "first_candidate_score_exposure", "timestamp": exposure_time,
                          "dataset_sha256": dataset_sha,
                          "freeze_statement_sha256": freeze["statement_sha256"]}
    if (_digest(freeze_statement) != freeze["statement_sha256"]
            or _digest(exposure_statement) != exposure["statement_sha256"]):
        raise ValueError("detached statement digest mismatch")
    for label, statement in (("freeze", freeze), ("exposure", exposure)):
        if type(statement["evidence"]) is not str or not statement["evidence"].strip() or len(statement["evidence"]) > 512:
            raise ValueError(f"{label} evidence reference invalid")
    if type(measurement) is not dict or set(measurement) != {
            "dataset_sha256", "manifest_sha256", "candidate_roster_sha256", "freeze_statement_sha256", "measured_at"}:
        raise ValueError("measurement binding schema invalid")
    if (measurement["dataset_sha256"] != dataset_sha or measurement["manifest_sha256"] != manifest_sha
            or measurement["candidate_roster_sha256"] != receipt["candidate_roster"]["sha256"]
            or measurement["freeze_statement_sha256"] != freeze["statement_sha256"]):
        raise ValueError("measurement identity binding mismatch")
    measured = _timestamp(measurement["measured_at"], "measurement timestamp")
    if not datetime.fromisoformat(freeze_time) <= datetime.fromisoformat(measured) <= datetime.fromisoformat(exposure_time):
        raise ValueError("measurement timestamp outside freeze/exposure interval")
    if not callable(verify_external):
        raise ValueError("external verifier required for structural handshake")
    for kind, statement in (("freeze", freeze), ("exposure", exposure)):
        if verify_external(kind, statement["signer"], statement["statement_sha256"], statement["evidence"]) is not True:
            raise ValueError("external verification handshake rejected")
    return {**result, "candidate_count": len(candidate),
            "prior_counts": {scope: receipt["prior_inventory"][scope]["count"] for scope in _SCOPES},
            "candidate_roster_sha256": receipt["candidate_roster"]["sha256"],
            "structural_overlap_checks": True}
