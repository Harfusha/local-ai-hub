"""Bounded publication of source-grounded *candidate* file-card observations.

This reuses the current preprocessing card, source reader and plan journal.
A machine-side exact checkout allowlist is mandatory. Git metadata alone
never authorizes publication. No new model calls, raw quotes or task receipts.
"""
from __future__ import annotations

import re
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Any
from uuid import uuid4

from .evidence import EvidenceStore, _evidence_path_under_root
from .repo_knowledge import RepoKnowledgeStore, _digest_value, _encode, _path_for, validate_knowledge_file
from .repo_knowledge_privacy import contains_private_project_data
from .repo_plan.schema_validation import RepoPlanConflictError, RepoPlanError, RepoPlanValidationError
from .repository_scope import RepositoryScopeError, authorized_repository_root, canonical_repository_root
from .source_slice import _line_break_count, locate_source_quotes
from .source_business_guards import BUSINESS_SOURCE_SUFFIXES, PARSED_BUSINESS_SUFFIXES

_GENERATOR = "preprocess-card-v1"
_PROCESS_GENERATOR = "preprocess-process-v1"
_BUSINESS_RULE_GENERATOR = "preprocess-business-rule-v1"
_BUSINESS = re.compile(
    r"\b(?:orders?|bookings?|reservations?|payments?|paid|refunds?|invoices?|"
    r"customers?|subscriptions?|pricing|discounts?|checkout|fulfillment|"
    r"objednáv\w*|rezervac\w*|platb\w*|faktur\w*|zákazník\w*)\b", re.IGNORECASE
)


def _is_test_code_path(path: str) -> bool:
    """Keep test assertions in test evidence instead of publishing them as domain rules."""
    relative = PurePosixPath(path)
    if relative.suffix.lower() not in (".py", ".sql", *PARSED_BUSINESS_SUFFIXES):
        return False
    if any(part.casefold() in {"test", "tests", "__tests__"} for part in relative.parts[:-1]):
        return True
    name = relative.name
    return bool(
        re.match(r"(?i)^test[_-]", name)
        or re.search(r"(?i)(?:_test|\.test|\.spec)\.[^.]+$", name)
        or re.search(r"(?:Test|Tests|Spec)\.(?:java|cs|kt)$", name)
    )


def auto_publish_authorized(config: Mapping[str, Any], root: str) -> bool:
    try:
        # Candidate writes use the same repository-root authorization as
        # ordinary repository operations. The shared project manifest,
        # source digest checks, and human-edit preservation remain in force.
        return canonical_repository_root(authorized_repository_root(config, root)) == canonical_repository_root(root)
    except (RepositoryScopeError, OSError, ValueError):
        return False


def source_business_scan_enabled(config: Mapping[str, Any], root: str) -> bool:
    """Only scan checkouts already authorized for shared knowledge publication."""
    if not auto_publish_authorized(config, root):
        return False
    try:
        manifest, _revision = RepoKnowledgeStore(root, read_only=True).manifest()
        return manifest.get("mode") == "shared"
    except (RepoPlanError, OSError, ValueError):
        return False


def _generation_digest(record: Mapping[str, Any]) -> str:
    copied = dict(record)
    provenance = dict(copied["provenance"])
    provenance.pop("generated_digest", None)
    copied["provenance"] = provenance
    return _digest_value(copied)


def candidate_from_file_card(
    store: RepoKnowledgeStore, path: str, source_digest: str, card: Mapping[str, Any], model: str,
) -> dict[str, Any] | None:
    """Only use exact source-matching quotes attached to business-related card fields."""
    from .repo_task_handoff import _safe_relative_path

    if not _safe_relative_path(path) or path.startswith(".local-ai-hub/"):
        return None
    if model.startswith("deterministic-") or not isinstance(card, Mapping):
        return None
    evidence = card.get("evidence")
    if not isinstance(evidence, list):
        return None
    candidates = []
    for item in evidence[:32]:
        if not isinstance(item, Mapping) or item.get("field") not in {"purpose", "side_effects", "risks"}:
            continue
        value, quote = item.get("value"), item.get("quote")
        if (
            isinstance(value, str) and 1 <= len(value) <= 500 and _BUSINESS.search(value)
            and isinstance(quote, str) and 4 <= len(quote) <= 500
        ):
            candidates.append((value, quote))
    if not candidates:
        return None
    source = _evidence_path_under_root(str(store.root), path, strict=True)
    if source is None:
        return None
    located = locate_source_quotes(
        str(store.root), path, [quote for _, quote in candidates], expected_file_sha256=source_digest,
    )
    if located.get("success") is not True or located.get("relative_path") != path:
        return None
    if _evidence_path_under_root(str(store.root), path, strict=True) != source:
        return None
    statements = []
    locators = []
    for (value, _quote), match in zip(candidates, located["matches"]):
        if match is None or value in statements:
            continue
        statements.append(value)
        locators.append({
            "schema_version": 1, "path": path, "content_digest": source_digest,
            "start_line": match["start_line"], "end_line": match["end_line"],
        })
        if len(statements) >= 3:
            break
    if not statements:
        return None
    manifest, _ = store.manifest()
    record: dict[str, Any] = {
        "schema_version": 1, "project_id": manifest["project_id"], "kind": "observation",
        "id": "auto-" + _digest_value([_GENERATOR, path])[:24],
        "payload": {
            "title": "Business candidate from file card",
            "statement": "Unreviewed source-card interpretation; verify behavior: " + "; ".join(statements),
            "layer": "interpretation",
        },
        "provenance": {"origin_kind": "deterministic" if model == "deterministic" else "model",
                       "generator": _GENERATOR},
        "evidence": locators, "relations": [],
    }
    if contains_private_project_data(record):
        return None
    record["provenance"]["generated_digest"] = _generation_digest(record)
    validate_knowledge_file(_path_for(record["kind"], record["id"]), _encode(record))
    return record


def publish_file_card_candidate(
    config: Mapping[str, Any], root: str, path: str, source_digest: str,
    card: Mapping[str, Any], model: str,
) -> str:
    """Update only an untouched generated candidate, never a human-edited record."""
    if not auto_publish_authorized(config, root):
        return "not_authorized"
    try:
        store = RepoKnowledgeStore(root)
        manifest, manifest_revision = store.manifest()
        if manifest["mode"] != "shared":
            return "not_shared"
        record = candidate_from_file_card(store, path, source_digest, card, model)
        if record is None:
            return "no_candidate"
        if record["project_id"] != manifest["project_id"]:
            return "changed"
        try:
            prior = store.get("observation", record["id"], verify_sources=False)
        except FileNotFoundError:
            prior = None
        if prior is not None:
            current = prior["record"]
            provenance = current["provenance"]
            if (
                provenance.get("generator") != _GENERATOR
                or provenance.get("generated_digest") != _generation_digest(current)
                or "review_ref" in provenance
            ):
                return "human_preserved"
            if current == record:
                return "unchanged"
            expected = prior["revision"]
        else:
            expected = ""

        def authorized() -> bool:
            try:
                return (
                    auto_publish_authorized(config, root)
                    and store.manifest()[1] == manifest_revision
                    and EvidenceStore.portable_source_status(record["evidence"][0], root=root) == "matching_file"
                )
            except (OSError, RepoPlanError):
                return False

        result = store.save(record, expected_revision=expected, owner="preprocess-knowledge",
                            idempotency_key=str(uuid4()), authorize_write=authorized)
        return "published" if result.get("success") else "unavailable"
    except FileNotFoundError:
        return "uninitialized"
    except (OSError, RepoPlanError, ValueError, RuntimeError):
        return "unavailable"


@lru_cache(maxsize=2)
def _first_rule_lines(source: str, digest: str) -> dict[tuple[str, str], int]:
    """Find legacy ID locations once per source generation, across pages."""
    first: dict[tuple[str, str], int] = {}
    for rule in _source_publication_items(source, digest)[0]:
        value, quote, line = rule.get("value"), rule.get("quote"), rule.get("line_start")
        if isinstance(value, str) and isinstance(quote, str) and type(line) is int:
            key = (value.strip(), quote)
            first[key] = min(first.get(key, line), line)
    return first


def business_rule_candidate_from_file_card(
    store: RepoKnowledgeStore, path: str, source_digest: str,
    card: Mapping[str, Any], model: str,
) -> list[dict[str, Any]]:
    """Build individually reviewable business-rule records from exact source quotes."""
    from .repo_task_handoff import _safe_relative_path

    if not _safe_relative_path(path) or path.startswith(".local-ai-hub/") or _is_test_code_path(path):
        return []
    if model.startswith("deterministic-") or not isinstance(card, Mapping):
        return []
    evidence = card.get("evidence")
    if not isinstance(evidence, list):
        return []
    candidates = []
    for item in evidence[:64]:
        if not isinstance(item, Mapping) or item.get("field") != "business_rules":
            continue
        value, quote = item.get("value"), item.get("quote")
        statement = value.strip() if isinstance(value, str) else ""
        if (statement and len(statement) <= 500
                and isinstance(quote, str) and 4 <= len(quote) <= 500):
            line = item.get("line_start") if model == "source-ast-guard" else None
            candidates.append((statement, quote, line if type(line) is int and line > 0 else None))
        if len(candidates) >= 16:
            break
    if not candidates:
        return []
    source = _evidence_path_under_root(str(store.root), path, strict=True)
    if source is None:
        return []
    located = locate_source_quotes(
        str(store.root), path, [quote for _, quote, _ in candidates],
        expected_file_sha256=source_digest, line_starts=[line for _, _, line in candidates],
    )
    if located.get("success") is not True or located.get("relative_path") != path:
        return []
    if _evidence_path_under_root(str(store.root), path, strict=True) != source:
        return []
    manifest, _ = store.manifest()
    records: list[dict[str, Any]] = []
    # Preserve the original ID for the first occurrence across publication pages.
    first_lines = _first_rule_lines(str(source), source_digest) if model == "source-ast-guard" else {}
    seen: set[tuple[str, str, int, int]] = set()
    for (statement, _quote, _line), match in zip(candidates, located["matches"]):
        if match is None:
            continue
        identity = (statement, _quote, match["start_line"], match["end_line"])
        if identity in seen:
            continue
        seen.add(identity)
        id_parts = [_BUSINESS_RULE_GENERATOR, path, _quote, statement]
        if model == "source-ast-guard" and match["start_line"] != first_lines.get((statement, _quote)):
            id_parts.append(match["start_line"])
        record: dict[str, Any] = {
            "schema_version": 1, "project_id": manifest["project_id"],
            "kind": "business_rule",
            "id": "auto-rule-" + _digest_value(id_parts)[:24],
            "payload": {
                "title": "Business rule candidate from source",
                "statement": "Unreviewed business-rule interpretation; verify against behavior: " + statement,
                "layer": "interpretation",
            },
            "provenance": {"origin_kind": "deterministic" if model == "source-ast-guard" else "model",
                           "generator": _BUSINESS_RULE_GENERATOR},
            "evidence": [{
                "schema_version": 1, "path": path, "content_digest": source_digest,
                "start_line": match["start_line"], "end_line": match["end_line"],
            }],
            "relations": [],
        }
        if contains_private_project_data(record):
            continue
        record["provenance"]["generated_digest"] = _generation_digest(record)
        validate_knowledge_file(_path_for(record["kind"], record["id"]), _encode(record))
        records.append(record)
    return records


def publish_source_guard_candidates(config: Mapping[str, Any], root: str, path: str, source_digest: str) -> str:
    """Publish reviewable source guards through the existing authorized writer."""
    from .repo_task_handoff import _safe_relative_path
    from .source_business_guards import source_business_rule_evidence

    if not path.lower().endswith(BUSINESS_SOURCE_SUFFIXES) or not _safe_relative_path(path) or not auto_publish_authorized(config, root):
        return "not_authorized"
    if _is_test_code_path(path):
        return "no_candidate"
    source = _evidence_path_under_root(root, path, strict=True)
    if source is None:
        return "unavailable"
    evidence = source_business_rule_evidence(source, source_digest)
    if not evidence:
        return "no_candidate"
    return publish_business_rule_card_candidate(config, root, path, source_digest,
                                                {"evidence": evidence}, "source-ast-guard")


def publish_business_rule_card_candidate(
    config: Mapping[str, Any], root: str, path: str, source_digest: str,
    card: Mapping[str, Any], model: str,
) -> str:
    """Publish a source-bound draft while preserving human edits and review state."""
    if not auto_publish_authorized(config, root):
        return "not_authorized"
    try:
        store = RepoKnowledgeStore(root)
        manifest, manifest_revision = store.manifest()
        if manifest["mode"] != "shared":
            return "not_shared"
        records = business_rule_candidate_from_file_card(store, path, source_digest, card, model)
        if not records:
            return "no_candidate"
        outcomes = []
        for record in records:
            if record["project_id"] != manifest["project_id"]:
                outcomes.append("changed")
                continue
            try:
                prior = store.get("business_rule", record["id"], verify_sources=False)
            except FileNotFoundError:
                prior = None
            if prior is not None:
                current = prior["record"]
                provenance = current["provenance"]
                if (provenance.get("generator") != _BUSINESS_RULE_GENERATOR
                        or provenance.get("generated_digest") != _generation_digest(current)
                        or "review_ref" in provenance):
                    outcomes.append("human_preserved")
                    continue
                if current == record:
                    outcomes.append("unchanged")
                    continue
                expected = prior["revision"]
            else:
                expected = ""

            def authorized() -> bool:
                try:
                    return (
                        auto_publish_authorized(config, root)
                        and store.manifest()[1] == manifest_revision
                        and EvidenceStore.portable_source_status(record["evidence"][0], root=root)
                        == "matching_file"
                    )
                except (OSError, RepoPlanError):
                    return False

            try:
                result = store.save(record, expected_revision=expected, owner="preprocess-business-rules",
                                    idempotency_key=str(uuid4()), authorize_write=authorized)
            except RepoPlanConflictError:
                return "writer_conflict"
            except RepoPlanValidationError:
                return "writer_invalid_record"
            except OSError:
                return "writer_io_error"
            outcomes.append("published" if result.get("success") else "unavailable")
        if "unavailable" in outcomes:
            return "unavailable"
        if "changed" in outcomes:
            return "changed"
        if "published" in outcomes:
            return "published"
        if "human_preserved" in outcomes:
            return "human_preserved"
        return "unchanged"
    except FileNotFoundError:
        return "uninitialized"
    except (OSError, RepoPlanError, ValueError, RuntimeError):
        return "unavailable"


def publish_source_transition_process_candidate(config: Mapping[str, Any], root: str, path: str, source_digest: str) -> str:
    """Publish an observed state-change fragment through the authorized writer."""
    from .repo_task_handoff import _safe_relative_path
    from .source_business_guards import source_state_transition_process

    if not path.lower().endswith(BUSINESS_SOURCE_SUFFIXES) or not _safe_relative_path(path) or not auto_publish_authorized(config, root):
        return "not_authorized"
    if _is_test_code_path(path):
        return "no_candidate"
    source = _evidence_path_under_root(root, path, strict=True)
    if source is None:
        return "unavailable"
    card = source_state_transition_process(source, source_digest)
    if card is None:
        return "no_candidate"
    return publish_process_card_candidate(config, root, path, source_digest, card, "source-ast-transition")


def _legacy_process_identity(card: Mapping[str, Any]) -> tuple[str, tuple[int, int]] | None:
    evidence = card.get("evidence")
    if not isinstance(evidence, list) or len(evidence) != 1 or not isinstance(evidence[0], Mapping):
        return None
    item = evidence[0]
    line, quote = item.get("line_start"), item.get("quote")
    if type(line) is not int or line < 1 or not isinstance(quote, str) or not quote:
        return None
    signature = _digest_value([card.get("process_flow"),
                               [{key: value for key, value in item.items() if key != "line_start"}]])
    # Match the exact locator's physical CR/LF/CRLF semantics (a trailing
    # newline belongs to its own line); Unicode separators are not source lines.
    return signature, (line, line + _line_break_count(quote, 0, len(quote) - 1))


def _legacy_process_locations(cards: list[dict[str, Any]]) -> dict[str, frozenset[tuple[int, int]]]:
    groups: dict[str, set[tuple[int, int]]] = {}
    for card in cards:
        if card.get("attached_decision") is True:
            continue  # This new source kind already has location-bound IDs.
        identity = _legacy_process_identity(card)
        if identity is not None:
            signature, location = identity
            groups.setdefault(signature, set()).add(location)
    return {signature: frozenset(locations) for signature, locations in groups.items()}


@dataclass(frozen=True)
class _SourceCardIndex:
    ids: frozenset[int]
    locations: dict[str, frozenset[tuple[int, int]]]

    @classmethod
    def from_cards(cls, cards: list[dict[str, Any]]) -> "_SourceCardIndex":
        return cls(frozenset(map(id, cards)), _legacy_process_locations(cards))


@lru_cache(maxsize=2)
def _source_publication_items(source_path: str, source_digest: str) -> tuple[
    list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], _SourceCardIndex, _SourceCardIndex
]:
    """Reuse extraction across bounded publication pages for the same source."""
    from pathlib import Path
    from .source_business_guards import (source_attached_decision_processes, source_business_rule_evidence,
                                         source_state_transition_processes)
    from .source_business_sequences import source_call_sequence_processes

    source = Path(source_path)
    rules = source_business_rule_evidence(source, source_digest, strict=True, observation_limit=None)
    transitions = (source_state_transition_processes(source, source_digest, observations=rules)
                   if source.suffix.lower() == ".py" or any(
                       item.get("source_kind") == "python_state_transition" or "condition" in item
                       for item in rules
                   ) else [])
    transitions.extend(source_attached_decision_processes(source, source_digest, observations=rules))
    sequences = source_call_sequence_processes(source, source_digest, limit=None)
    if source.suffix.lower() == ".py" and transitions and sequences:
        sequence_quotes = {
            (evidence.get("line_start"), evidence.get("quote"))
            for card in sequences
            for evidence in card.get("evidence", [])
            if isinstance(evidence, dict) and isinstance(evidence.get("quote"), str)
        }
        if sequence_quotes:
            transitions = [
                card for card in transitions
                if not any(
                    isinstance(evidence, dict)
                    and (evidence.get("line_start"), evidence.get("quote")) in sequence_quotes
                    for evidence in card.get("evidence", [])
                )
            ]
    # The cached lists retain the objects while the identity indexes are used.
    return rules, transitions, sequences, _SourceCardIndex.from_cards(transitions), _SourceCardIndex.from_cards(sequences)


def _source_publication_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def publish_source_business_page(
    config: Mapping[str, Any], root: str, path: str, source_digest: str, *, offset: int = 0,
) -> dict[str, Any]:
    """Publish at most 16 observations. A failed page can be replayed safely."""
    from .repo_task_handoff import _safe_relative_path
    from .source_business_guards import BUSINESS_SOURCE_MAX_BYTES, _BusinessParserUnavailable
    from .source_slice import MAX_SOURCE_BYTES

    def result(status: str, next_offset: int | None = None) -> dict[str, Any]:
        return {"status": status, "next_offset": next_offset}

    if type(offset) is not int or offset < 0:
        return result("invalid_cursor")
    if not path.lower().endswith(BUSINESS_SOURCE_SUFFIXES) or not _safe_relative_path(path):
        return result("no_candidate")
    if not auto_publish_authorized(config, root):
        return result("not_authorized")
    if _is_test_code_path(path):
        return result("no_candidate")
    source = _evidence_path_under_root(root, path, strict=True)
    if source is None:
        return result("source_unavailable")
    # Publication requires a portable locator that can be verified by the
    # canonical source reader. Parsing larger files cannot establish it.
    publication_limit = min(BUSINESS_SOURCE_MAX_BYTES, MAX_SOURCE_BYTES)
    try:
        before = source.stat()
        if not stat.S_ISREG(before.st_mode):
            return result("source_read_error")
        if before.st_size > publication_limit:
            return result("analysis_limited")
    except OSError:
        return result("source_read_error")
    identity = _source_publication_identity(before)

    def identity_status() -> str | None:
        if _evidence_path_under_root(root, path, strict=True) != source:
            return "source_changed"
        try:
            observed = source.stat()
        except FileNotFoundError:
            return "source_changed"
        except OSError:
            return "source_read_error"
        if (not stat.S_ISREG(observed.st_mode) or _source_publication_identity(observed) != identity):
            return "source_changed"
        return None

    def source_status() -> str | None:
        if (status := identity_status()) is not None:
            return status
        try:
            if EvidenceStore._hash_source_file(source) != source_digest:
                return "source_changed"
        except (OSError, ValueError, RuntimeError):
            return identity_status() or "source_read_error"
        return identity_status()

    def rejected_page(status: str) -> dict[str, Any]:
        if status == "source_changed":
            # Extraction may have cached an incomplete result for the old
            # digest. These two tiny derived LRUs own no persisted data.
            _source_publication_items.cache_clear()
            _first_rule_lines.cache_clear()
        return result(status)

    if (status := source_status()) is not None:
        return result(status)
    try:
        rules, transitions, sequences, transition_ids, sequence_ids = _source_publication_items(str(source), source_digest)
    except _BusinessParserUnavailable:
        return rejected_page(identity_status() or "analysis_limited")
    except OSError:
        return rejected_page(identity_status() or "source_read_error")
    if (status := identity_status()) is not None:
        return rejected_page(status)

    total = len(rules) + len(transitions) + len(sequences)
    if offset > total:
        return rejected_page(source_status() or "invalid_cursor")
    end = min(offset + 16, total)
    outcomes = []
    rule_end = min(end, len(rules))
    if offset < rule_end:
        outcomes.append(publish_business_rule_card_candidate(
            config, root, path, source_digest, {"evidence": rules[offset:rule_end]}, "source-ast-guard"))
    transition_start = max(offset, len(rules)) - len(rules)
    transition_end = min(end, len(rules) + len(transitions)) - len(rules)
    for card in transitions[transition_start:max(transition_start, transition_end)]:
        model = "source-ast-decision" if card.get("attached_decision") is True else "source-ast-transition"
        outcomes.append(_publish_process_card_candidate(
            config, root, path, source_digest, card, model, source_cards=transition_ids))
    sequence_start = max(offset, len(rules) + len(transitions)) - len(rules) - len(transitions)
    sequence_end = min(end, total) - len(rules) - len(transitions)
    for card in sequences[sequence_start:max(sequence_start, sequence_end)]:
        outcomes.append(_publish_process_card_candidate(
            config, root, path, source_digest, card, "source-ast-sequence", source_cards=sequence_ids))
    for status in ("not_authorized", "not_shared", "uninitialized", "changed"):
        if status in outcomes:
            return result(status)
    # A writer may have declined every stale quote as no_candidate while a
    # source changed during extraction. Never advance such a checkpoint.
    if (status := source_status()) is not None:
        return rejected_page(status)
    for failure in ("writer_conflict", "writer_invalid_record", "writer_io_error"):
        if failure in outcomes:
            return result(failure)
    if "unavailable" in outcomes:
        return result("writer_unavailable")
    status = next((value for value in ("published", "human_preserved", "unchanged") if value in outcomes),
                  "no_candidate")
    return result(status, end if end < total else None)


def publish_source_business_candidates(config: Mapping[str, Any], root: str, path: str, source_digest: str) -> str:
    """Synchronous convenience entry point. Background scans use the page API."""
    offset = 0
    outcomes = []
    while True:
        page = publish_source_business_page(config, root, path, source_digest, offset=offset)
        status = page["status"]
        if not isinstance(status, str):
            raise ValueError("Invalid source publication status")
        if status not in {"published", "human_preserved", "unchanged", "no_candidate"}:
            return status
        outcomes.append(status)
        if page["next_offset"] is None:
            return next((value for value in ("published", "human_preserved", "unchanged") if value in outcomes),
                        "no_candidate")
        offset = page["next_offset"]


def process_candidate_from_file_card(
    store: RepoKnowledgeStore, path: str, source_digest: str,
    card: Mapping[str, Any], model: str,
) -> dict[str, Any] | None:
    return _process_candidate_from_file_card(store, path, source_digest, card, model)


def _process_candidate_from_file_card(
    store: RepoKnowledgeStore, path: str, source_digest: str,
    card: Mapping[str, Any], model: str, *, source_cards: list[dict[str, Any]] | _SourceCardIndex | None = None,
    prior_records: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any] | None:
    """Build an unreviewed process interpretation from a grounded file card."""
    from .repo_task_handoff import _safe_relative_path
    from .repo_knowledge_graph import validate_process_flow

    if (not _safe_relative_path(path) or path.startswith(".local-ai-hub/") or _is_test_code_path(path)
            or model.startswith("deterministic-") or not isinstance(card, Mapping)):
        return None
    flow = card.get("process_flow")
    evidence = card.get("evidence")
    if not isinstance(flow, Mapping) or not isinstance(evidence, list):
        return None
    try:
        validate_process_flow(flow)
    except RepoPlanError:
        return None
    source = _evidence_path_under_root(str(store.root), path, strict=True)
    if source is None:
        return None
    cards: list[dict[str, Any]] | _SourceCardIndex = []
    if model == "source-ast-transition":
        from .source_business_guards import source_business_rule_evidence, source_state_transition_processes

        cards = (source_cards if source_cards is not None else source_state_transition_processes(
            source, source_digest, observations=source_business_rule_evidence(source, source_digest, observation_limit=None)))
        if not (id(card) in cards.ids if isinstance(cards, _SourceCardIndex) else card in cards):
            return None
    elif model == "source-ast-decision":
        from .source_business_guards import source_attached_decision_processes

        cards = source_cards if source_cards is not None else source_attached_decision_processes(source, source_digest)
        if not (id(card) in cards.ids if isinstance(cards, _SourceCardIndex) else card in cards):
            return None
    elif model == "source-ast-sequence":
        from .source_business_sequences import source_call_sequence_processes

        cards = source_cards if source_cards is not None else source_call_sequence_processes(source, source_digest, limit=None)
        if not (id(card) in cards.ids if isinstance(cards, _SourceCardIndex) else card in cards):
            return None
    quotes = [item for item in evidence[:192]
              if isinstance(item, Mapping) and item.get("field") == "process_flow"
              and isinstance(item.get("quote"), str) and 4 <= len(item["quote"]) <= 500]
    if not quotes:
        return None
    source_models = {"source-ast-transition", "source-ast-sequence", "source-ast-decision"}
    located = locate_source_quotes(
        str(store.root), path, [item["quote"] for item in quotes[:32]], expected_file_sha256=source_digest,
        line_starts=[item.get("line_start") if model in source_models
                     and type(item.get("line_start")) is int else None for item in quotes[:32]],
    )
    if located.get("success") is not True or located.get("relative_path") != path:
        return None
    match = next((item for item in located["matches"] if item is not None), None)
    if match is None:
        return None
    if _evidence_path_under_root(str(store.root), path, strict=True) != source:
        return None
    identity_parts = ([_PROCESS_GENERATOR, path, model, card["process_flow"],
                       (card["evidence"] if model == "source-ast-decision" else
                        [{key: value for key, value in item.items() if key != "line_start"} for item in card["evidence"]])]
                      if model in source_models else [_PROCESS_GENERATOR, path])
    record_id = "auto-proc-" + _digest_value(identity_parts)[:24]
    if model in {"source-ast-transition", "source-ast-sequence"}:
        identity = _legacy_process_identity(card)
        if identity is None:
            return None
        signature, _ = identity
        groups = cards.locations if isinstance(cards, _SourceCardIndex) else _legacy_process_locations(cards)
        locations = groups.get(signature, frozenset())
        observed_location = (match["start_line"], match["end_line"])
        if not locations:
            return None
        if len(locations) > 1:
            if observed_location not in locations:
                return None
            # Keep the legacy ID at its already verified current source span,
            # rather than moving an existing record just because earlier source
            # order changed. Distinct other spans receive deterministic suffix IDs.
            try:
                prior = store.get("process", record_id, verify_sources=False)
            except FileNotFoundError:
                prior = None
            if prior_records is not None:
                prior_records[record_id] = prior
            owner: tuple[int, int] | None = min(locations)
            if prior is not None:
                current = prior["record"]
                provenance = current["provenance"]
                generated = (provenance.get("generator") == _PROCESS_GENERATOR
                             and provenance.get("generated_digest") == _generation_digest(current)
                             and "review_ref" not in provenance)
                matching = {(ref["start_line"], ref["end_line"]) for ref in current["evidence"]
                            if ref.get("path") == path and ref.get("content_digest") == source_digest
                            and (ref.get("start_line"), ref.get("end_line")) in locations}
                if len(matching) > 1:
                    return None  # The legacy ID has no unique current owner.
                if generated and current["payload"].get("flow") != flow:
                    return None
                if matching:
                    owner = next(iter(matching))
                elif not generated:
                    # No exact current witness for the human's old location.
                    # Preserve it untouched; every current duplicate gets its
                    # own location ID instead of claiming the old review.
                    owner = None
                elif any(ref.get("path") == path and ref.get("content_digest") == source_digest
                         for ref in current["evidence"]):
                    return None  # A conflicting current generated location is not inferred.
            if observed_location != owner:
                record_id = "auto-proc-" + _digest_value([*identity_parts, match["start_line"]])[:24]
    manifest, _ = store.manifest()
    record: dict[str, Any] = {
        "schema_version": 1, "project_id": manifest["project_id"], "kind": "process",
        "id": record_id,
        "payload": {
            "title": "Unreviewed process candidate",
            "statement": f"Process-flow interpretation from {path}; verify every step and transition against behavior.",
            "layer": "interpretation", "flow": dict(flow),
        },
        "provenance": {"origin_kind": "deterministic" if model in source_models else "model",
                       "generator": _PROCESS_GENERATOR},
        "evidence": [{
            "schema_version": 1, "path": path, "content_digest": source_digest,
            "start_line": match["start_line"], "end_line": match["end_line"],
        }],
        "relations": [],
    }
    if contains_private_project_data(record):
        return None
    record["provenance"]["generated_digest"] = _generation_digest(record)
    validate_knowledge_file(_path_for(record["kind"], record["id"]), _encode(record))
    return record


def publish_process_card_candidate(
    config: Mapping[str, Any], root: str, path: str, source_digest: str,
    card: Mapping[str, Any], model: str,
) -> str:
    """Publish a source-bound process candidate inside an authorized repository."""
    return _publish_process_card_candidate(config, root, path, source_digest, card, model)


def _publish_process_card_candidate(
    config: Mapping[str, Any], root: str, path: str, source_digest: str,
    card: Mapping[str, Any], model: str, *, source_cards: list[dict[str, Any]] | _SourceCardIndex | None = None,
) -> str:
    """Reuse only candidates extracted in the current source-publication batch."""
    if not auto_publish_authorized(config, root):
        return "not_authorized"
    try:
        store = RepoKnowledgeStore(root)
        manifest, manifest_revision = store.manifest()
        if manifest["mode"] != "shared":
            return "not_shared"
        prior_records: dict[str, dict[str, Any] | None] = {}
        record = _process_candidate_from_file_card(store, path, source_digest, card, model,
                                                   source_cards=source_cards, prior_records=prior_records)
        if record is None:
            return "no_candidate"
        if record["id"] in prior_records:
            prior = prior_records[record["id"]]
        else:
            try:
                prior = store.get("process", record["id"], verify_sources=False)
            except FileNotFoundError:
                prior = None
        if prior is not None:
            current = prior["record"]
            provenance = current["provenance"]
            if (provenance.get("generator") != _PROCESS_GENERATOR
                    or provenance.get("generated_digest") != _generation_digest(current)
                    or "review_ref" in provenance):
                return "human_preserved"
            if current == record:
                return "unchanged"
            expected = prior["revision"]
        else:
            expected = ""

        def authorized() -> bool:
            try:
                return (
                    auto_publish_authorized(config, root)
                    and store.manifest()[1] == manifest_revision
                    and EvidenceStore.portable_source_status(record["evidence"][0], root=root) == "matching_file"
                )
            except (OSError, RepoPlanError):
                return False

        try:
            result = store.save(
                record, expected_revision=expected, owner="preprocess-process-knowledge",
                idempotency_key=str(uuid4()), authorize_write=authorized,
            )
        except RepoPlanConflictError:
            return "writer_conflict"
        except RepoPlanValidationError:
            return "writer_invalid_record"
        except OSError:
            return "writer_io_error"
        return "published" if result.get("success") else "unavailable"
    except (OSError, RepoPlanError, ValueError, RuntimeError):
        return "unavailable"
