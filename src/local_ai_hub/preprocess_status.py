from __future__ import annotations

from contextlib import closing, nullcontext
import json
import errno
from itertools import islice
import logging
import math
from pathlib import Path
import sqlite3
import stat
import time
from typing import Any, Callable, Iterator

from .preprocess_card_store import ENRICHABLE_DETERMINISTIC_MODELS, ENRICHABLE_MODEL_PLACEHOLDERS
from .preprocess_write_actor import BatchRolledBackError, WriteOutcomeUnknown
from .project_config import ProjectConfigError
from .process_utils import canonical_root

logger = logging.getLogger(__name__)
_STATUS_CACHE_TTL_SECONDS = 3.0


def _safe_error_class(value: Any) -> str | None:
    if (not isinstance(value, str) or not value.isascii() or not value.isidentifier()
            or not 1 <= len(value) <= 64):
        return None
    return value


_NOMIC_FAILURE_STAGES = frozenset({
    "reservation_claim", "reservation_keepalive", "owner_initialization",
    "owned_session_entry", "receipt_validation", "route_validation",
    "document_split", "embedding_dispatch", "vector_validation",
})


def _safe_nomic_failure_details(value: Any) -> dict[str, str] | None:
    """Retain only bounded typed Nomic failure identifiers, never exception text."""
    if not isinstance(value, dict):
        return None
    stage = value.get("failure_stage")
    error_type = value.get("failure_type")
    code = value.get("failure_code")
    if type(stage) is not str or stage not in _NOMIC_FAILURE_STAGES:
        return None
    if (type(error_type) is not str or not error_type.isascii()
            or not error_type.isidentifier() or not 1 <= len(error_type) <= 48):
        return None
    result = {"failure_stage": stage, "failure_type": error_type}
    if code is not None:
        if (type(code) is not str or not code.isascii() or not code.isidentifier()
                or code.lower() != code or not 3 <= len(code) <= 48):
            return None
        result["failure_code"] = code
    return result


def _preprocess_error_code(error: Exception) -> str | None:
    """Classify known failures without exposing paths or exception messages."""
    explicit = _safe_error_class(getattr(error, "error_code", None))
    if explicit:
        return explicit
    if isinstance(error, ProjectConfigError):
        return _safe_error_class(error.code)
    if isinstance(error, WriteOutcomeUnknown):
        return "write_outcome_unknown"
    if isinstance(error, (sqlite3.Error, BatchRolledBackError)):
        code = (error.cause_sqlite_code if isinstance(error, BatchRolledBackError)
                else getattr(error, "sqlite_errorcode", None))
        if type(code) is int:
            return {
                sqlite3.SQLITE_FULL: "storage_full",
                sqlite3.SQLITE_BUSY: "storage_busy",
                sqlite3.SQLITE_LOCKED: "storage_busy",
                sqlite3.SQLITE_CORRUPT: "storage_corrupt",
                sqlite3.SQLITE_NOTADB: "storage_corrupt",
            }.get(code & 255)
    if isinstance(error, PermissionError):
        return "access_denied"
    if isinstance(error, FileNotFoundError):
        return "file_not_found"
    if isinstance(error, TimeoutError):
        return "operation_timeout"
    if isinstance(error, OSError) and error.errno == errno.ENOSPC:
        return "storage_full"
    return None


_PROJECT_FAILURE_DETAILS = {
    "backend_outcome_unknown": "Project generation outcome is unknown; inspect the backend before resuming.",
    "backend_output_truncated": "Project generation output was truncated; check the model context and output limits.",
    "backend_generation_failed": "Project generation returned no usable card; check the model route before resuming.",
    "context_budget_exceeded": "Project generation exceeded its context budget; check the configured context limit.",
}


def _project_recovery_action(status: str, paused: bool, error_code: str | None,
                             unknown_cards: int, terminal_cards: int,
                             retry_after: float = 0) -> str | None:
    """Describe recovery without exposing raw errors or replaying unknown work."""
    if status in {"missing", "unavailable"} or error_code in {
        "project_root_missing", "preprocess_root_volume_unavailable", "preprocess_root_inaccessible",
    }:
        return "restore_project_access"
    if error_code == "project_cleanup_pending":
        return "inspect_cleanup_pending"
    if unknown_cards or error_code in {"project_stats_unreadable", "project_retry_state_unreadable"} or (error_code and "outcome_unknown" in error_code):
        return "inspect_unknown_outcome"
    if error_code == "inventory_incomplete":
        return "wait_for_retry" if not paused and retry_after > 0 else "preprocess_refresh"
    if status == "stale":
        return "restore_project_access"
    if status == "waiting" and not paused and retry_after > 0:
        return "wait_for_retry"
    if status == "error":
        # Legacy or incomplete records cannot establish whether a step ran.
        # Do not recommend replay of a paused operation without its cause.
        if paused and not error_code:
            return "inspect_unknown_outcome"
        return "preprocess_resume" if paused else "wait_for_retry"
    if terminal_cards:
        return "preprocess_resume"
    return None


def _file_card_enrichment_state(pending: int, unknown: int, terminal: int) -> str:
    """Keep unresolved enrichment distinct from a completed file index."""
    if unknown:
        return "outcome_unknown"
    if terminal:
        return "failed"
    return "pending" if pending else "complete"


def _projected_preprocess_status(status: str, enrichment: str) -> str:
    """Report lifecycle readiness separately from the persisted index phase."""
    if status != "complete":
        return status
    if enrichment in {"outcome_unknown", "failed"}:
        return "error"
    return "waiting" if enrichment == "pending" else status


_CARD_FAILURE_REASONS = {
    "context_budget_exceeded_pre_dispatch": "context_budget_exceeded_pre_dispatch",
    "model card output was truncated": "output_truncated",
    "model card output was incomplete": "output_incomplete",
    "compact card failed source line or schema validation": "source_validation_failed",
    "compact card expansion failed": "compact_expansion_failed",
    "expanded compact card failed schema validation": "card_schema_failed",
    "model card claim is missing source-grounded evidence": "source_validation_failed",
    "source hash changed before card commit": "source_changed",
    "source changed during enrichment": "source_changed",
}


def fetch_card_failure_reasons(con: sqlite3.Connection, roots: list[str], model: str,
                               pipeline: str, max_bytes: int) -> dict[str, dict[str, int]]:
    """Project only known failure categories; never return stored error text."""
    result: dict[str, dict[str, int]] = {}
    cases = " ".join("WHEN ? THEN ?" for _ in _CARD_FAILURE_REASONS)
    reason_params = tuple(value for pair in _CARD_FAILURE_REASONS.items() for value in pair)
    for batch in root_batches(roots):
        placeholders = ",".join("?" for _ in batch)
        rows = con.execute(
            f"""SELECT f.root,CASE WHEN e.status='outcome_unknown' THEN 'outcome_unknown'
                  ELSE CASE e.last_error {cases} ELSE 'unclassified_failure' END END AS reason,
                  COUNT(*) AS n FROM file_refs f
                JOIN content_cards c ON c.card_key=f.card_key
                JOIN file_card_enrichment e ON e.content_hash=f.content_hash
                  AND e.model=? AND e.pipeline_version=?
                WHERE f.root IN ({placeholders}) AND c.model IN ({ENRICHABLE_MODEL_PLACEHOLDERS})
                  AND f.size<=? AND e.status IN ('failed','outcome_unknown','terminal_failure')
                GROUP BY f.root,reason""",
            (*reason_params, model, pipeline, *batch, *ENRICHABLE_DETERMINISTIC_MODELS, max_bytes),
        )
        for root, reason, count in rows:
            counts = result.setdefault(str(root), {})
            counts[reason] = counts.get(reason, 0) + int(count)
    return result


def _error_age_seconds(value: Any, now: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    timestamp = float(value)
    if not math.isfinite(timestamp) or timestamp > now:
        return None
    return round(max(0.0, now - timestamp), 1)

__all__ = [
    "_project_git_identity",
    "calculate_speed_and_eta",
    "derive_preprocess_status",
    "fetch_derived_index_counts",
    "fetch_file_and_external_counts",
    "fetch_index_file_counts",
    "fetch_rag_workspace_stats",
    "format_global_diagnostic",
    "format_status_details",
    "root_batches",
]


_GIT_POINTER_MAX_BYTES = 1024


def _read_git_status_pointer(path: Path) -> str | None:
    # Status polling must not read an unbounded corrupt pointer before
    # truncating it, nor use a truncated path as repository identity.
    with path.open("rb") as stream:
        raw = stream.read(_GIT_POINTER_MAX_BYTES + 1)
    if len(raw) > _GIT_POINTER_MAX_BYTES:
        return None
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    if not text or "\x00" in text or "\n" in text or "\r" in text:
        return None
    return text


def _project_git_identity(root: str) -> tuple[str, bool]:
    """Return a local Git common-dir identity without guessing from path names."""
    if not isinstance(root, str) or not root.strip() or "\x00" in root:
        return "", False
    try:
        resolved_root = Path(root).resolve(strict=False)
        marker = resolved_root / ".git"
        if marker.is_dir():
            return str(marker.resolve(strict=False)), False
        if not marker.is_file():
            return str(resolved_root), False

        marker_text = _read_git_status_pointer(marker)
        if marker_text is None:
            return str(resolved_root), False
        prefix, separator, raw_git_dir = marker_text.partition(":")
        if prefix.strip().casefold() != "gitdir" or not separator or not raw_git_dir.strip():
            return str(resolved_root), False
        git_dir = Path(raw_git_dir.strip())
        if not git_dir.is_absolute():
            git_dir = resolved_root / git_dir
        git_dir = git_dir.resolve(strict=False)

        common_dir_file = git_dir / "commondir"
        if not common_dir_file.is_file():
            return str(git_dir), False
        raw_common_dir = _read_git_status_pointer(common_dir_file)
        if raw_common_dir is None:
            return str(resolved_root), False
        common_dir = Path(raw_common_dir)
        if not common_dir.is_absolute():
            common_dir = git_dir / common_dir
        common_dir = common_dir.resolve(strict=False)
        return str(common_dir), common_dir != git_dir
    except (OSError, RuntimeError, ValueError):
        return "", False


def project_directory_available(root: str) -> bool | None:
    path = Path(root)
    if not path.is_absolute():
        return None
    try:
        return stat.S_ISDIR(path.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return None


def _metadata_only_worktree_alias(root: str) -> bool | None:
    """Detect Codex worktree folders containing only known generated metadata."""
    path = Path(root)
    parts = tuple(part.casefold() for part in path.parts)
    if not any(parts[i:i + 2] == (".codex", "worktrees") for i in range(len(parts) - 2)):
        return False
    try:
        entries = list(islice(path.iterdir(), 4))
        if len(entries) > 3:
            return False
        names = {entry.name.casefold(): entry for entry in entries}
        if ".serena" not in names or not names[".serena"].is_dir():
            return False
        if any(name not in {".serena", ".local-ai-hub", "screenshots"} for name in names):
            return False
        if any(entry.is_symlink() for entry in entries):
            return False
        if "screenshots" in names and (not names["screenshots"].is_dir()
                                       or next(names["screenshots"].iterdir(), None) is not None):
            return False
        hub = names.get(".local-ai-hub")
        if hub is not None:
            if not hub.is_dir():
                return False
            children = list(islice(hub.iterdir(), 2))
            if children:
                if len(children) != 1 or children[0].name.casefold() != "local" or children[0].is_symlink():
                    return False
                if not children[0].is_dir():
                    return False
                local = list(islice(children[0].iterdir(), 3))
                if len(local) > 2:
                    return False
                for item in local:
                    if item.is_symlink():
                        return False
                    if item.name.casefold() == "repo-plan-storage.lock" and item.is_file():
                        continue
                    if (item.name.casefold() == "intents" and item.is_dir()
                            and next(item.iterdir(), None) is None):
                        continue
                    return False
        return True
    except (OSError, ValueError):
        return None


def root_batches(values: list[str], batch_size: int = 400) -> Iterator[list[str]]:
    """Yield successive slices of values up to batch_size."""
    for offset in range(0, len(values), batch_size):
        yield values[offset : offset + batch_size]


def fetch_rag_workspace_stats(
    rag: Any, rows: list[Any], *, include_vector_coverage: bool = False,
) -> dict[str, dict[str, object]] | None:
    """Read RAG workspace statistics if available."""
    rag_workspace_stats: dict[str, dict[str, object]] | None = None
    rag_stats_reader = getattr(rag, "workspace_stats", None)
    if callable(rag_stats_reader):
        try:
            workspaces = list(dict.fromkeys(
                str(row["workspace"]) for row in rows if row["workspace"]
            ))
            raw_rag_stats = rag_stats_reader(workspaces, include_vector_coverage=include_vector_coverage)
            if isinstance(raw_rag_stats, dict):
                rag_workspace_stats = raw_rag_stats
        except Exception as exc:
            logger.debug("RAG workspace status unavailable (%s)", type(exc).__name__)
    return rag_workspace_stats


def fetch_file_and_external_counts(
    con: sqlite3.Connection,
    roots: list[str],
    enrich_stubs: bool,
    enrichment_model: str,
    enrichment_pipeline: str,
    file_card_max_bytes: int,
    *,
    inventory_observations: dict[str, tuple[Any, ...]] | None = None,
) -> tuple[
    dict[str, tuple[int, int, int, int]],
    dict[str, dict[str, dict[str, Any]]],
    dict[str, int],
    dict[str, int],
    dict[str, int],
    dict[str, int],
]:
    """Batch-fetch file counts, external index states, and pending stub card counts."""
    file_counts: dict[str, tuple[int, int, int, int]] = {}
    external_by_root: dict[str, dict[str, dict[str, Any]]] = {value: {} for value in roots}
    pending_stub_counts: dict[str, int] = {}
    failed_enrichment_counts: dict[str, int] = {}
    unknown_enrichment_counts: dict[str, int] = {}
    terminal_enrichment_counts: dict[str, int] = {}

    for batch in root_batches(roots):
        placeholders = ",".join("?" for _ in batch)
        count_sql = f"""SELECT root, COUNT(*) AS n,
                SUM(CASE WHEN card_key IS NOT NULL THEN 1 ELSE 0 END) AS cards,
                SUM(CASE WHEN needs_hash=0 AND content_hash<>'' THEN 1 ELSE 0 END) AS hashed,
                SUM(CASE WHEN COALESCE(rag_hash,'')=content_hash AND content_hash<>'' THEN 1 ELSE 0 END) AS ragged
            FROM file_refs WHERE root IN ({placeholders}) GROUP BY root"""
        count_rows = None
        if inventory_observations is not None:
            # Keep the existing covering count pass; join only its bounded
            # aggregate rows to the same-read registration identity. No
            # source_index/card payload join on passive status.
            try:
                count_rows = con.execute(
                    f"""WITH counted AS ({count_sql})
                    SELECT p.root,COALESCE(c.n,0),COALESCE(c.cards,0),
                        COALESCE(c.hashed,0),COALESCE(c.ragged,0),
                        p.registered_at,p.workspace,p.status,p.generation,
                        p.inventory_request_generation,p.inventory_completed_generation,
                        p.inventory_hash,p.phase
                    FROM projects p LEFT JOIN counted c ON p.root=c.root
                    WHERE p.root IN ({placeholders})""",
                    (*batch,*batch),
                ).fetchall()
            except sqlite3.Error as exc:
                if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                    raise
                # A legacy registry/schema keeps existing diagnostics;
                # no authoritative inventory observation is manufactured.
                pass
            if count_rows is not None:
                for item in count_rows:
                    inventory_observations[str(item[0])] = (*item[5:],int(item[1]))
        if count_rows is None:
            count_rows = con.execute(count_sql, batch).fetchall()
        file_counts.update({
            str(count_row[0]): (
                int(count_row[1] or 0), int(count_row[2] or 0),
                int(count_row[3] or 0), int(count_row[4] or 0),
            )
            for count_row in count_rows
        })
        if enrich_stubs:
            # One root-scoped enrichment pass. The canonical composite PK
            # (content_hash, model, pipeline_version) guarantees at most one
            # outcome per eligible path. Keep the separate cheap covering
            # index file-total count above (no outer enrichment join for
            # unrelated/noneligible references).
            outcome_rows = con.execute(
                f"""SELECT f.root,
                    SUM(CASE WHEN e.status IS NULL OR e.status='failed' THEN 1 ELSE 0 END),
                    COUNT(DISTINCT CASE WHEN e.status IN ('failed','terminal_failure') THEN f.content_hash END),
                    SUM(CASE WHEN e.status='outcome_unknown' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN e.status='terminal_failure' THEN 1 ELSE 0 END),
                    COUNT(e.content_hash)
                    FROM file_refs f
                    JOIN content_cards c ON c.card_key=f.card_key
                    LEFT JOIN file_card_enrichment e ON e.content_hash=f.content_hash
                        AND e.model=? AND e.pipeline_version=?
                        AND e.status IN ('failed','outcome_unknown','terminal_failure')
                    WHERE f.root IN ({placeholders})
                      AND c.model IN ({ENRICHABLE_MODEL_PLACEHOLDERS})
                      AND f.size<=? GROUP BY f.root""",
                (enrichment_model, enrichment_pipeline, *batch, *ENRICHABLE_DETERMINISTIC_MODELS, file_card_max_bytes),
            ).fetchall()
            for item in outcome_rows:
                project_root = str(item[0])
                # Keep the original sparse maps: only positive pending rows
                # or actual failed/unknown/terminal outcomes create entries.
                if item[1]:
                    pending_stub_counts[project_root] = int(item[1])
                if item[5]:
                    failed_enrichment_counts[project_root] = int(item[2] or 0)
                    unknown_enrichment_counts[project_root] = int(item[3] or 0)
                    terminal_enrichment_counts[project_root] = int(item[4] or 0)
        external_rows = con.execute(
            f"SELECT root,backend,status,error,updated_at FROM external_index_state WHERE root IN ({placeholders})",
            batch,
        ).fetchall()
        for external_row in external_rows:
            external_error = str(external_row[3] or "")
            updated_at = float(external_row[4] or 0)
            has_external_error = bool(external_error)
            external_by_root[str(external_row[0])][str(external_row[1])] = {
                "status": str(external_row[2]),
                # The stored exception detail can contain local paths or
                # provider data. Expose only whether it exists and its age.
                "error_class": None,
                "error_age_seconds": _error_age_seconds(updated_at, time.time()) if has_external_error else None,
                "updated_at": updated_at,
            }

    return file_counts, external_by_root, pending_stub_counts, failed_enrichment_counts, unknown_enrichment_counts, terminal_enrichment_counts


_BUSINESS_CARD_STATUS_MAX_BYTES = 1_048_576
_BUSINESS_SOURCE_SCAN_STATES = (
    "pending", "complete", "partial", "authorization_unavailable", "publication_unavailable", "unknown",
)
_BUSINESS_PAGE_SCAN_STATES = ("pending", "complete", "partial", "disabled")
_BUSINESS_SOURCE_FAILURE_CODES = (
    "not_authorized", "not_shared", "uninitialized", "changed",
    "source_unavailable", "source_changed", "source_read_error", "writer_unavailable",
    "writer_conflict", "writer_invalid_record", "writer_io_error",
    "analysis_limited", "unexpected_publication_outcome",
)
# These are deliberately only known status/counter scalars. Never select
# evidence, claims, quotes, paths, prompts, arbitrary strings or draft content.
_BUSINESS_CARD_STATUS_FIELDS = (
    ("", "synthesis_pending", "bool", ()),
    ("source_scan", "status", "enum", _BUSINESS_SOURCE_SCAN_STATES),
    ("source_scan", "scanned_files", "count", ()),
    ("source_scan", "skipped_files", "count", ()),
    ("source_scan", "limited_files", "count", ()),
    ("source_scan", "current_file_observations_processed", "count", ()),
    ("source_scan", "last_failure_code", "enum", _BUSINESS_SOURCE_FAILURE_CODES),
    ("page_scan", "status", "enum", _BUSINESS_PAGE_SCAN_STATES),
    ("page_scan", "processed_files", "count", ()),
    ("page_scan", "generated_pages", "count", ()),
    ("page_scan", "failed_pages", "count", ()),
    ("page_scan", "truncated_files", "count", ()),
    ("page_scan", "uncited_evidence", "count", ()),
    ("coverage", "source_files", "count", ()),
    ("coverage", "files_with_current_cards", "count", ()),
    ("coverage", "files_with_business_evidence", "count", ()),
    ("coverage", "truncated", "bool", ()),
    ("coverage", "complete", "bool", ()),
    ("coverage", "source_check_limit_reached", "bool", ()),
)
_BUSINESS_CARD_STATUS_SECTIONS = ("source_scan", "page_scan", "coverage")


def _business_progress_state(state: str, *, updated_at: Any = None) -> dict[str, Any]:
    return {
        "scope": "selected_project_cached_card_metadata", "state": state,
        "card_updated_at": _wall_timestamp(updated_at), "source_freshness_checked": False,
        "source_scan": None, "page_scan": None, "coverage": None, "synthesis_pending": None,
    }


def _scoped_business_card_status_query() -> str:
    fields: list[str] = []
    for section, key, kind, choices in _BUSINESS_CARD_STATUS_FIELDS:
        path = "$.business_logic." + (section + "." if section else "") + key
        value = f"json_extract(card, '{path}')"
        value_type = f"json_type(card, '{path}')"
        if kind == "count":
            safe = f"CASE WHEN {value_type}='integer' AND typeof({value})='integer' AND {value}>=0 THEN {value} END"
        elif kind == "bool":
            safe = f"CASE {value_type} WHEN 'true' THEN 1 WHEN 'false' THEN 0 END"
        else:
            literals = ",".join(f"'{choice}'" for choice in choices)
            safe = f"CASE WHEN {value_type}='text' AND {value} IN ({literals}) THEN {value} END"
        fields.extend((value_type, safe))
    sections = ",".join(f"json_type(card, '$.business_logic.{section}')" for section in _BUSINESS_CARD_STATUS_SECTIONS)
    # Materialize only the selected primary-key row. The nested CASE keeps
    # oversized JSON out of json_valid/json_extract entirely. The full card
    # never crosses the SQLite connection boundary.
    return f"""WITH scoped AS MATERIALIZED (
        SELECT root, updated_at, length(CAST(card_json AS BLOB)) AS byte_size,
               CASE WHEN length(CAST(card_json AS BLOB)) <= {_BUSINESS_CARD_STATUS_MAX_BYTES}
                    THEN CASE WHEN json_valid(card_json) THEN card_json END END AS card
        FROM project_cards WHERE root=?
    )
    SELECT root, byte_size, updated_at, json_type(card),
           json_type(card, '$.business_logic'), {sections}, {",".join(fields)}
    FROM scoped"""


def _decode_business_card_status(row: Any) -> dict[str, Any]:
    size, updated_at, card_type, business_type = row[1:5]
    if type(size) is not int or size < 0:
        return _business_progress_state("invalid_card", updated_at=updated_at)
    if size > _BUSINESS_CARD_STATUS_MAX_BYTES:
        return _business_progress_state("card_too_large", updated_at=updated_at)
    if card_type != "object" or business_type not in {"object", "null", None}:
        return _business_progress_state("invalid_card", updated_at=updated_at)
    receipt = _business_progress_state("not_reported", updated_at=updated_at)
    if business_type != "object":
        return receipt
    section_types = dict(zip(_BUSINESS_CARD_STATUS_SECTIONS, row[5:8]))
    sections: dict[str, dict[str, Any]] = {section: {} for section in _BUSINESS_CARD_STATUS_SECTIONS}
    malformed = any(value not in {"object", "null", None} for value in section_types.values())
    for index, (section, key, kind, choices) in enumerate(_BUSINESS_CARD_STATUS_FIELDS):
        value_type, value = row[8 + 2 * index:10 + 2 * index]
        if section and section_types[section] != "object":
            continue
        if value_type in {None, "null"}:
            continue
        if kind == "bool":
            valid = value_type in {"true", "false"} and type(value) is int and value in {0, 1}
            value = bool(value) if valid else None
        elif kind == "count":
            valid = value_type == "integer" and type(value) is int and value >= 0
        else:
            valid = value_type == "text" and isinstance(value, str) and value in choices
        if not valid:
            malformed = True
            continue
        if section:
            sections[section][key] = value
        else:
            receipt[key] = value

    coverage = sections["coverage"]
    total = coverage.get("source_files")
    if type(total) is int:
        for key in ("files_with_current_cards", "files_with_business_evidence"):
            count = coverage.get(key)
            if type(count) is int and count > total:
                coverage.pop(key)
                malformed = True
    for section, values in sections.items():
        receipt[section] = values or None
    scan_partial = any(
        values.get("status") in {"partial", "unknown", "authorization_unavailable", "publication_unavailable"}
        or (bool(values) and "status" not in values)
        for values in (sections["source_scan"], sections["page_scan"])
    ) or coverage.get("truncated") is True or coverage.get("complete") is False
    if malformed or scan_partial:
        receipt["state"] = "partial"
    elif any(sections.values()) or receipt["synthesis_pending"] is not None:
        receipt["state"] = "recorded"
    return receipt


def _business_progress_for_project(
    root: str, observations: dict[str, dict[str, Any]], *, root_available: bool | None, metadata_only: bool | None,
) -> dict[str, Any]:
    if root_available is not True or metadata_only:
        return _business_progress_state("unavailable")
    return observations.get(root, _business_progress_state("no_project_card"))


def fetch_derived_index_counts(
    con: sqlite3.Connection,
    roots: list[str],
    *,
    business_card_observations: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """Batch-fetch counts; only an explicitly scoped status may project cached business metadata."""
    if business_card_observations is not None:
        if len(roots) > 1:
            raise ValueError("Business card status requires one selected project")
        business_card_observations.clear()
    source_counts: dict[str, int] = {}
    module_counts: dict[str, int] = {}
    project_card_counts: dict[str, int] = {}
    for batch in root_batches(roots):
        placeholders = ",".join("?" for _ in batch)
        for table, target in (
            ("source_index", source_counts),
            ("module_cards", module_counts),
            ("project_cards", project_card_counts),
        ):
            if table == "project_cards" and business_card_observations is not None:
                # project_cards.root is the primary key; the selected query
                # replaces this count query rather than adding a read.
                for card_row in con.execute(_scoped_business_card_status_query(), batch):
                    card_root = str(card_row[0])
                    target[card_root] = 1
                    business_card_observations[card_root] = _decode_business_card_status(card_row)
                continue
            count_rows = con.execute(
                f"SELECT root, COUNT(*) FROM {table} WHERE root IN ({placeholders}) GROUP BY root",
                batch,
            ).fetchall()
            target.update({str(count_row[0]): int(count_row[1] or 0) for count_row in count_rows})
    return source_counts, module_counts, project_card_counts


_INVENTORY_OBSERVATION_FIELDS = (
    "registered_at", "workspace", "status", "generation",
    "inventory_request_generation", "inventory_completed_generation",
    "inventory_hash", "phase",
)


def _passive_content_coverage(
    row: sqlite3.Row | dict[str, Any], root_available: bool | None, metadata_only: bool | None,
    status: str, observations: dict[str, tuple[Any, ...]], *, checkpoint_readable: bool,
) -> dict[str, Any]:
    """Report observed inventory, not unmeasured source/card content readiness."""
    if root_available is False:
        eligibility = "missing"
    elif root_available is not True or metadata_only is None:
        eligibility = "uninspectable"
    elif metadata_only:
        eligibility = "metadata_only"
    else:
        eligibility = "checkout_candidate"
    result: dict[str, str | int | bool | None] = {
        "scope": "inventory_metadata_only",
        "state": "not_measured" if eligibility == "checkout_candidate" else "unavailable",
        "preprocessing_eligibility": eligibility,
        "configured_phases_complete": eligibility == "checkout_candidate" and status == "complete",
        "inventory_state": "unknown",
        "observed_inventory_files": None,
        "source_index_current_files": None,
        "linked_current_card_files": None,
        "content_ready": None,
    }
    if eligibility != "checkout_candidate" or not checkpoint_readable:
        return result
    recorded = observations.get(str(row["root"]))
    if recorded is None or len(recorded) != len(_INVENTORY_OBSERVATION_FIELDS) + 1:
        return result
    try:
        identity = tuple(row[key] for key in _INVENTORY_OBSERVATION_FIELDS)
    except (KeyError, IndexError, TypeError):
        return result
    if tuple(recorded[:-1]) != identity:
        return result
    registered_at, workspace, recorded_status, generation, requested, completed, digest, phase = identity
    total = recorded[-1]
    if (_wall_timestamp(registered_at) is None or type(workspace) is not str or not workspace
            or type(recorded_status) is not str or not recorded_status
            or type(generation) is not int or generation < 0
            or type(requested) is not int or type(completed) is not int or not 0 <= completed == requested
            or type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)
            or type(phase) is not str or not phase or phase == "inventory"
            or type(total) is not int or total < 0):
        return result
    result.update(inventory_state="known_empty" if total == 0 else "known_nonempty",
                  observed_inventory_files=total)
    return result


def _registered_content_summary(projects: list[dict[str, Any]], *, scope: str) -> dict[str, Any]:
    coverage = [project["content_coverage"] for project in projects]
    checkout = [item for item in coverage if item["preprocessing_eligibility"] == "checkout_candidate"]
    known = [item for item in checkout if item["inventory_state"] != "unknown"]
    empty = sum(item["inventory_state"] == "known_empty" for item in known)
    return {
        "scope": scope, "registered_projects": len(projects),
        "checkout_candidates": len(checkout),
        "metadata_only_projects": sum(item["preprocessing_eligibility"] == "metadata_only" for item in coverage),
        "missing_projects": sum(item["preprocessing_eligibility"] == "missing" for item in coverage),
        "uninspectable_projects": sum(item["preprocessing_eligibility"] == "uninspectable" for item in coverage),
        "configured_phases_complete": sum(item["configured_phases_complete"] for item in checkout),
        "inventory_known_empty": empty, "inventory_known_nonempty": len(known) - empty,
        "inventory_unknown": len(checkout) - len(known),
        "observed_inventory_files": sum(item["observed_inventory_files"] for item in known) if known or not checkout else None,
        "observed_inventory_projects": len(known),
        "observed_file_totals_scope": "known_inventory_only",
        "content_coverage_state": "not_measured",
        "source_index_current_files": None, "linked_current_card_files": None, "content_ready_projects": None,
    }


def _index_file_count_snapshot(
    index: Any | None,
    label: str,
    scope_roots: list[str],
) -> tuple[dict[str, int], bool]:
    """Query once; missing or failed index must not masquerade as zero."""
    result: dict[str, int] = {}
    if not scope_roots:
        return result, True
    if index is None:
        return result, False
    try:
        with closing(index._connect()) as index_con:
            for batch in root_batches(scope_roots):
                placeholders = ",".join("?" for _ in batch)
                count_rows = index_con.execute(
                    f"SELECT root, COUNT(*) FROM files WHERE root IN ({placeholders}) GROUP BY root",
                    batch,
                ).fetchall()
                result.update({str(count_row[0]): int(count_row[1] or 0) for count_row in count_rows})
    except sqlite3.Error as exc:
        logger.warning("%s status unavailable (%s)", label, type(exc).__name__)
        return result, False
    return result, True


def fetch_index_file_counts(index: Any | None, label: str, scope_roots: list[str]) -> dict[str, int]:
    """Compatibility projection of observed external index file counts."""
    return _index_file_count_snapshot(index, label, scope_roots)[0]


def _observed_file_progress(phase: str, total: int, *, hashed: int, code_indexed: int | None,
                            deterministic: int | None, lexical: int, rag_synced: int,
                            usable_cards: int) -> dict[str, Any] | None:
    """Actual counts, not a promise every registered file is eligible or indexed."""
    observed = {
        "hash": (hashed, "hashed"), "code_index": (code_indexed, "code_indexed"),
        "deterministic": (deterministic, "deterministic_indexed"), "lexical": (lexical, "lexical_indexed"),
        "rag": (rag_synced, "rag_file_refs_synced"), "files": (usable_cards, "file_cards_usable"),
    }.get(phase)
    if observed is None or type(observed[0]) is not int or not 0 <= observed[0] <= total:
        return None
    return {"completed": observed[0], "total": total, "unit": "files",
            "scope": "registered_files", "basis": observed[1]}


def _wall_timestamp(value: Any) -> float | None:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        return None
    return float(value)


def _retry_timestamp(value: Any) -> float | None:
    # SQLite can contain nonnumeric or nonfinite values after a damaged restore.
    if value is None:
        return 0.0
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def _delay_seconds(value: Any, sampled_at: float) -> float | None:
    timestamp = _wall_timestamp(value)
    return round(max(0.0, timestamp - sampled_at), 1) if timestamp is not None else None


_MAINTENANCE_SLICE_KEYS = frozenset({
    "orphan_content_cards", "cache_expiry:generation", "cache_expiry:embeddings",
    "cache_expiry:repo-results", "cache_expiry:generation-stale",
})
_MAINTENANCE_STATES = frozenset({"running", "committed", "deferred", "skipped", "disabled", "unavailable"})
_MAINTENANCE_REASONS = frozenset({
    "invalid_cursor_or_clock", "invalid_card_identity", "reference_roots_unavailable_or_overflow",
    "card_transaction_unconfirmed", "cache_owner_unavailable", "foreground_or_mode_busy",
    "foreground_state_unavailable", "cache_slice_unconfirmed", "ttl_disabled", "unconfirmed",
})


def _storage_maintenance_projection(value: Any) -> dict[str, Any] | None:
    if (not isinstance(value, dict) or value.get("scope") != "process_local_bounded_slices"
            or not isinstance(value.get("slices"), dict)):
        return None

    def record(raw: Any) -> dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        state = raw.get("state")
        attempted, finished = _wall_timestamp(raw.get("attempted_at")), _wall_timestamp(raw.get("finished_at"))
        if (type(state) is not str or state not in _MAINTENANCE_STATES or attempted is None
                or (finished is None) != (state == "running")):
            return None
        reason = raw.get("reason")
        removed = raw.get("committed_removed_rows")
        more = raw.get("more_in_this_pass")
        return {
            "state": state, "attempted_at": attempted, "finished_at": finished,
            "reason": reason if type(reason) is str and reason in _MAINTENANCE_REASONS else None,
            "committed_removed_rows": removed if state == "committed" and type(removed) is int and removed >= 0 else None,
            "more_in_this_pass": more if state == "committed" and type(more) is bool else None,
        }

    slices: dict[str, Any] = {}
    for key in _MAINTENANCE_SLICE_KEYS:
        raw = value["slices"].get(key)
        if not isinstance(raw, dict):
            continue
        latest = record(raw.get("latest"))
        committed = record(raw.get("last_committed"))
        if latest is not None:
            slices[key] = {"latest": latest, "last_committed": committed if committed and committed["state"] == "committed" else None}
    return {"scope": "process_local_bounded_slices", "slices": slices}


def calculate_speed_and_eta(
    *,
    root: str,
    status_str: str,
    phase_str: str,
    phase_pct: float,
    total_files: int,
    effective_file_cards: int,
    rag_files: int,
    hashed_files: int,
    ci_count: int,
    det_count: int,
    source_count: int,
    external_indexes: dict[str, Any],
    speed_tracker: dict[str, tuple[str, list[tuple[float, int]]]],
    stats_lock: Any | None,
    row_updated_at: float | None,
    phase_progress_counts: dict[str, Any] | None = None,
) -> tuple[str, str, float | None]:
    """Observed current-phase work rate and age, not row-heartbeat freshness.

    Legacy count arguments remain accepted; only matching measured count
    evidence may support an estimate of remaining work.
    """
    def sample() -> tuple[list[tuple[float, int]], float | None]:
        # Sample the clock under the same lock as the history so a concurrent
        # real work sample cannot look like a future/stale event.
        now = time.monotonic()
        entry = speed_tracker.get(root)
        if not isinstance(entry, tuple) or len(entry) != 2 or entry[0] != phase_str:
            return [], None
        history = entry[1]
        if not history:
            return [], None
        valid = [(t, c) for t, c in history if now - 30.0 <= t <= now and c > 0]
        last = history[-1][0]
        age = max(0.0, now - last) if last <= now else None
        # Retain exactly the last real sample after the rate window expires;
        # a later status heartbeat must not make progress appear fresh.
        if len(valid) != len(history):
            speed_tracker[root] = (phase_str, valid or history[-1:])
        return valid, age

    if stats_lock is not None:
        with stats_lock:
            valid, progress_age_seconds = sample()
    else:
        valid, progress_age_seconds = sample()

    if status_str == "complete":
        return "ready", "0s", progress_age_seconds
    if status_str != "running":
        return "idle", "—", progress_age_seconds
    if phase_str == "complete":
        return "finalizing", "next checkpoint", progress_age_seconds

    rate = 0.0
    if len(valid) >= 2:
        dt = valid[-1][0] - valid[0][0]
        if dt > 0:
            rate = round(sum(c for _, c in valid[1:]) / max(0.5, dt), 1)

    unit = {
        "hash": "files/s", "code_index": "files/s", "deterministic": "files/s",
        "lexical": "files/s", "rag": "files/s",
        "files": "cards/s", "file_card_enrichment": "cards/s",
    }.get(phase_str)
    basis = {
        "hash": "hashed", "code_index": "code_indexed", "deterministic": "deterministic_indexed",
        "lexical": "lexical_indexed", "rag": "rag_file_refs_synced",
    }.get(phase_str)
    remaining = None
    if basis is not None and isinstance(phase_progress_counts, dict):
        completed, total = phase_progress_counts.get("completed"), phase_progress_counts.get("total")
        if (phase_progress_counts.get("basis") == basis
                and phase_progress_counts.get("unit") == "files"
                and phase_progress_counts.get("scope") == "registered_files"
                and type(completed) is int and type(total) is int and 0 <= completed <= total
                and total > 0):
            remaining = total - completed

    if remaining == 0:
        return "finalizing", "next phase", progress_age_seconds
    if rate > 0.05 and unit is not None:
        speed = f"{rate:.1f} {unit}"
        if remaining is None:
            # Generated card rate is not the rate of all usable cards;
            # module/project/optional phases have no compatible file denominator.
            return speed, "—", progress_age_seconds
        eta_seconds = max(1, math.ceil(remaining / rate))
        if eta_seconds < 60:
            eta = f"{eta_seconds}s"
        elif eta_seconds < 3600:
            eta = f"{eta_seconds // 60}m {eta_seconds % 60}s"
        else:
            eta = f"{eta_seconds // 3600}h {(eta_seconds % 3600) // 60}m"
        return speed, "~" + eta, progress_age_seconds
    return "batch in progress", "measuring…" if remaining is not None else "—", progress_age_seconds


def _file_phase_percent(done: int, total: int) -> float:
    """Keep the one-decimal wire convention except at false endpoints."""
    if done <= 0:
        return 0.0
    if done >= total:
        return 100.0
    percent = (done / total) * 100
    rounded = round(percent, 1)
    if rounded == 0.0:
        return max(math.nextafter(0.0, 1.0), percent)
    if rounded == 100.0:
        return min(math.nextafter(100.0, 0.0), percent)
    return rounded


def _progress_label(percent: float) -> str:
    if 0 < percent < 0.1:
        return "<0.1%"
    if 99.9 < percent < 100:
        return ">99.9%"
    return f"{percent}%"


def format_status_details(
    *,
    row: Any,
    status_str: str,
    phase_str: str,
    phase_pct: float,
    overall_progress: float,
    total_files: int,
    effective_file_cards: int,
    pending_stub_cards: int,
    rag_files: int,
    hashed_files: int,
    ci_count: int,
    det_count: int,
    source_count: int,
    module_count: int,
    external_indexes: dict[str, Any],
    background_gpu: Any,
    bg_allowed: bool,
    project_limit: int,
    background_model_ready: Callable[[], bool] | None = None,
    phase_progress_counts: dict[str, Any] | None = None,
) -> tuple[bool, str, str, float, bool]:
    """Derive waiting state, waiting reason, and active detail string for a project row."""
    last_err = str(row["last_error"] or "")
    retry_after_val = _retry_timestamp(row["retry_after"]) or 0.0
    is_paused_row = bool(row["paused"])
    is_project_waiting = status_str == "waiting" and not is_paused_row
    is_model_waiting = bool(
        status_str == "running"
        and phase_str == "files"
        and pending_stub_cards
        and background_gpu is not None
        and (bool(getattr(background_gpu, "enabled", True))
             or bool(getattr(background_gpu, "cpu_fallback_enabled", False)))
        and not (background_model_ready() if background_model_ready is not None else background_gpu.ready())
    )
    is_scheduler_waiting = status_str == "running" and phase_str == "rag" and not bg_allowed
    is_queue_waiting = status_str == "queued" and not is_paused_row
    is_waiting_row = is_project_waiting or is_model_waiting or is_scheduler_waiting or is_queue_waiting

    waiting_reason = ""
    if status_str == "error":
        waiting_reason = "Project encountered an error"
    elif is_paused_row:
        waiting_reason = "Project is paused"
    elif is_project_waiting:
        waiting_reason = (
            "Waiting for preprocessing retry" if last_err
            else f"Waiting for preprocessing slot (max {project_limit})"
        )
    elif retry_after_val > time.time():
        waiting_reason = f"Cooldown ({int(retry_after_val - time.time())}s remaining)"
    elif status_str == "complete":
        waiting_reason = (
            f"Index complete; {pending_stub_cards} card enrichments remain"
            if pending_stub_cards
            else "Index complete"
        )
    elif is_model_waiting:
        waiting_reason = "Waiting for preprocessing model or resources"
    elif is_scheduler_waiting:
        waiting_reason = "Waiting for scheduler background capacity"
    elif status_str == "running":
        waiting_reason = f"Processing phase: {phase_str}"
    elif status_str == "queued":
        if not bg_allowed:
            waiting_reason = "Waiting for scheduler background capacity"
        else:
            waiting_reason = "Queued for worker execution"

    def index_detail(label: str, basis: str) -> str:
        # Legacy external-index fields default to zero on unavailable reads.
        # Only the existing typed observation proves zero/current counts.
        counts = phase_progress_counts
        if not isinstance(counts, dict) or counts.get("basis") != basis:
            return f"{label} · progress unavailable"
        complete, total = counts.get("completed"), counts.get("total")
        if (counts.get("scope") != "registered_files" or counts.get("unit") != "files"
                or type(complete) is not int or type(total) is not int or not 0 <= complete <= total):
            return f"{label} · progress unavailable"
        if total == 0:
            return f"{label} · no registered files"
        percent = _file_phase_percent(complete, total)
        return f"{label}: {complete}/{total} files ({_progress_label(percent)})"

    active_detail = ""
    if status_str == "error":
        active_detail = waiting_reason
    elif status_str == "complete":
        active_detail = (
            f"Index complete · {pending_stub_cards} awaiting enrichment"
            if pending_stub_cards
            else "Index complete"
        )
    elif is_paused_row:
        active_detail = "Project is paused"
    elif is_project_waiting or is_queue_waiting:
        active_detail = waiting_reason
    elif is_model_waiting:
        active_detail = (
            f"{waiting_reason}: {effective_file_cards}/{total_files} files "
            f"({_progress_label(phase_pct)}) · {pending_stub_cards} awaiting enrichment"
        )
    elif is_scheduler_waiting:
        active_detail = (
            f"{waiting_reason}: RAG-synced files {rag_files}/{total_files} "
            f"({_progress_label(phase_pct)})"
        )
    elif phase_str == "inventory":
        # Existing file refs may belong to the previous inventory generation.
        active_detail = "Discovering file inventory · total unknown"
    elif phase_str == "hash":
        active_detail = f"Hashing content: {hashed_files}/{total_files} files ({_progress_label(phase_pct)})"
    elif phase_str == "code_index":
        active_detail = index_detail("AST symbol extraction", "code_indexed")
    elif phase_str == "deterministic":
        active_detail = index_detail("Facts & routes extraction", "deterministic_indexed")
    elif phase_str in {"serena", "serena_optional"}:
        ext = external_indexes.get("serena")
        reported = ext.get("status") if isinstance(ext, dict) else None
        state = reported.strip() if isinstance(reported, str) and reported.strip() else "unknown"
        active_detail = f"Serena LSP project indexing ({state})"
    elif phase_str == "lexical":
        active_detail = f"FTS5 full-text indexing: {source_count}/{total_files} files ({_progress_label(phase_pct)})"
    elif phase_str == "rag":
        active_detail = f"RAG-synced files: {rag_files}/{total_files} files ({_progress_label(phase_pct)})"
    elif phase_str == "files":
        active_detail = f"Generating semantic cards: {effective_file_cards}/{total_files} files ({_progress_label(phase_pct)})"
        if pending_stub_cards:
            active_detail += f" · {pending_stub_cards} awaiting enrichment"
    elif phase_str == "modules":
        active_detail = f"Module graph synthesis ({module_count} modules)"
    elif phase_str == "project":
        active_detail = "Project architecture synthesis"
    elif phase_str == "hot_queries":
        active_detail = "Pre-warming top query embeddings & capsules"
    else:
        active_detail = f"Processing {phase_str} ({_progress_label(phase_pct)})"

    return (
        is_waiting_row,
        waiting_reason,
        active_detail,
        retry_after_val,
        is_paused_row,
    )


def format_global_diagnostic(
    *,
    enabled: bool,
    is_paused: bool,
    projects: list[dict[str, Any]],
    bg_allowed: bool,
    executing_projects: int | None = None,
) -> str:
    """Format global preprocessing diagnostic message."""
    if not enabled:
        return "Preprocessing is disabled in config (preprocessing.enabled = false)."
    if is_paused:
        return "Preprocessing is GLOBALLY PAUSED."
    if not projects:
        return "No projects registered. Register a repository path to start background preprocessing."
    if all(p["status"] == "missing" for p in projects):
        return "Registered project folders are unavailable."
    if any(p["status"] == "error" for p in projects):
        err_names = [p["project"] for p in projects if p["status"] == "error"]
        return f"Errors detected in project(s): {', '.join(err_names)}."
    if all(p["status"] == "complete" for p in projects):
        summary = f"Configured preprocessing phases complete for {len(projects)} registered project(s)."
        details = []
        for field, label in (
            ("pending_file_card_enrichment", "pending"),
            ("unknown_file_card_enrichment", "outcome unknown"),
            ("terminal_file_card_enrichment", "terminal failures"),
        ):
            total = 0
            for project in projects:
                count = project.get(field)
                if type(count) is not int or count < 0:
                    break
                total += count
            else:
                if total:
                    details.append(f"{total} {label}")
        return summary + (" File card enrichment: " + ", ".join(details) + "." if details else "")
    if all(p["status"] in {"complete", "stale"} for p in projects):
        return "Some registered worktree folders contain only metadata and need their checkouts restored."
    if not bg_allowed:
        return "Background processing is waiting for scheduler capacity."
    if any(project.get("status") == "queued" for project in projects):
        return "Background preprocessing is queued for worker execution."
    if any(project.get("waiting") for project in projects):
        if len(projects) == 1 and projects[0]["status"] == "waiting":
            reason = projects[0].get("waiting_reason")
            if isinstance(reason, str) and reason:
                return reason
        return "Background preprocessing is waiting for worker or model resources."
    if not any(project.get("status") == "running" for project in projects):
        return "No preprocessing projects are currently running."
    if executing_projects is None:
        return "Background preprocessing has running projects; worker activity is unconfirmed."
    if executing_projects == 0:
        return "Background preprocessing has running projects; no worker execution was observed."
    return "Background preprocessing is actively running."


def derive_preprocess_status(
    preprocessor: Any,
    root: str | None = None,
    *, include_vector_coverage: bool = False,
) -> dict[str, Any]:
    """Coalesce expensive global snapshots while keeping scoped reads independent."""
    if include_vector_coverage and not root:
        raise ValueError("vector coverage requires a selected project root")
    lock = getattr(preprocessor, "_global_status_lock", None)
    if root is None and lock is not None:
        with lock:
            return _derive_preprocess_status(preprocessor, root=root)
    return _derive_preprocess_status(preprocessor, root=root, include_vector_coverage=include_vector_coverage)


def _derive_preprocess_status(
    preprocessor: Any,
    root: str | None = None,
    *, include_vector_coverage: bool = False, selected_roots: tuple[str, ...] | None = None,
    read_deadline: float | None = None, include_global_metrics: bool = True,
    light_status: bool = False,
) -> dict[str, Any]:
    """Calculate and return live preprocessing status snapshot for all or a specific project."""
    now_mono = time.monotonic()
    key = (str(root), "vector_coverage") if include_vector_coverage else str(root or "__all__")
    mode_paused = not (
        preprocessor._background_work_allowed()
        if hasattr(preprocessor, "_background_work_allowed")
        else True
    )
    if not hasattr(preprocessor, "_status_cache"):
        preprocessor._status_cache = {}
    status_cache = preprocessor._status_cache
    cached = status_cache.get(key) if selected_roots is None else None
    if cached and cached.get("mode_paused") == mode_paused and now_mono - cached["time"] < _STATUS_CACHE_TTL_SECONDS:
        return dict(cached["data"])

    connection = (preprocessor._read_connection(deadline=read_deadline)
                  if read_deadline is not None else preprocessor._connect())
    with closing(connection) as con:
        if selected_roots is not None:
            if len(selected_roots) > 100:
                raise ValueError("Too many selected projects")
            placeholders = ",".join("?" for _ in selected_roots)
            rows = (con.execute(f"SELECT * FROM projects WHERE root IN ({placeholders})", selected_roots).fetchall()
                    if selected_roots else [])
        elif root is not None:
            norm_root = (
                preprocessor._root(root)
                if hasattr(preprocessor, "_root")
                else canonical_root(root)
            )
            rows = con.execute("SELECT * FROM projects WHERE root=?", (norm_root,)).fetchall()
        else:
            rows = con.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()

        # The global inventory is polled by the desktop. Counting chunks in
        # every RAG workspace can scan a multi-gigabyte store on each refresh.
        # File synchronization progress below comes from the registry; exact
        # RAG coverage is obtained for a selected project only.
        rag_coverage_deferred = root is None
        rag_workspace_stats = (
            None if rag_coverage_deferred
            else fetch_rag_workspace_stats(getattr(preprocessor, "rag", None), rows,
                                           include_vector_coverage=include_vector_coverage)
        )

        roots = [str(row["root"]) for row in rows]
        status_sampled_at = time.time()
        activity_reader = getattr(preprocessor, "project_step_activity", None)
        try:
            activity = activity_reader(roots) if callable(activity_reader) else None
        except (AttributeError, RuntimeError, TypeError, ValueError):
            activity = None
        activity_rows = activity.get("projects") if isinstance(activity, dict) else None
        activity_observed = isinstance(activity_rows, dict)
        readiness: list[bool] = []
        # Light rows defer filesystem identity and discard active details.
        # Avoid probing the worker for a readiness value we cannot report.
        background_gpu = None if light_status else getattr(preprocessor, "background_gpu", None)

        def background_model_ready() -> bool:
            # Only eligible file-phase rows need this probe. It reads shared
            # runtime/scheduler readiness once, not once per project.
            if not readiness:
                readiness.append(background_gpu is not None and bool(background_gpu.ready()))
            return readiness[0]

        incomplete_roots = [
            str(row["root"])
            for row in rows
            if str(row["status"] or "queued") != "complete"
            and str(row["phase"] or "inventory") != "complete"
        ]

        enrich_stubs = (
            preprocessor._file_card_enrichment_enabled()
            if hasattr(preprocessor, "_file_card_enrichment_enabled")
            else False
        )
        enrichment_model = (
            preprocessor._configured_preprocessing_model()
            if hasattr(preprocessor, "_configured_preprocessing_model")
            else ""
        )
        enrichment_pipeline = (
            preprocessor._file_card_pipeline_version()
            if hasattr(preprocessor, "_file_card_pipeline_version")
            else ""
        )
        cfg = getattr(preprocessor, "cfg", {}) or {}
        file_card_max_bytes = int(cfg.get("file_card_max_bytes", 180000))

        inventory_observations: dict[str, tuple[Any, ...]] = {}
        (
            file_counts,
            external_by_root,
            pending_stub_counts,
            failed_enrichment_counts,
            unknown_enrichment_counts,
            terminal_enrichment_counts,
        ) = fetch_file_and_external_counts(
            con=con,
            roots=roots,
            enrich_stubs=enrich_stubs,
            enrichment_model=enrichment_model,
            enrichment_pipeline=enrichment_pipeline,
            file_card_max_bytes=file_card_max_bytes,
            inventory_observations=inventory_observations,
        )
        failure_roots = [root for root in roots if failed_enrichment_counts.get(root)
                         or unknown_enrichment_counts.get(root) or terminal_enrichment_counts.get(root)]
        card_failure_reasons = fetch_card_failure_reasons(
            con, failure_roots, enrichment_model, enrichment_pipeline, file_card_max_bytes
        ) if failure_roots else {}

        business_card_observations: dict[str, dict[str, Any]] | None = (
            {} if root is not None and selected_roots is None and not include_vector_coverage else None
        )
        if business_card_observations is not None:
            source_counts, module_counts, project_card_counts = fetch_derived_index_counts(
                con, roots, business_card_observations=business_card_observations,
            )
        else:
            # Global and paged status keep the original covering-index counts.
            source_counts, module_counts, project_card_counts = fetch_derived_index_counts(con, roots)

        code_index_counts: dict[str, int]
        deterministic_counts: dict[str, int]
        if light_status:
            # External index connections do not share the bounded registry read.
            # Their normal connection path can wait on writers or initialize WAL.
            code_index_counts, code_index_known = {}, False
            deterministic_counts, deterministic_known = {}, False
        else:
            code_index_counts, code_index_known = _index_file_count_snapshot(
                getattr(preprocessor, "code_index", None), "Code-index", roots
            )
            deterministic_counts, deterministic_known = _index_file_count_snapshot(
                getattr(preprocessor, "deterministic", None), "Deterministic-index", incomplete_roots
            )

        from .preprocess_rag_routes import structural_rag_request_statuses

        rag_requests = ({str(row["root"]): {"recorded_status": "unknown"} for row in rows}
                        if light_status else structural_rag_request_statuses(
                            preprocessor, con, [(str(row["root"]), str(row["workspace"] or "")) for row in rows],
                        ))
        projects: list[dict[str, Any]] = []
        scheduler_background_allowed = (
            preprocessor._scheduler_background_allowed()
            if hasattr(preprocessor, "_scheduler_background_allowed")
            else True
        )
        bg_allowed = not mode_paused and (
            scheduler_background_allowed
            or getattr(preprocessor, "cpu_runs_during_foreground", False) is True
        )
        project_limit = (
            preprocessor._project_limit()
            if hasattr(preprocessor, "_project_limit")
            else getattr(preprocessor, "max_preprocessing_projects", 1)
        )
        phases = getattr(preprocessor, "PHASES", ())
        total_phases = len(phases)

        guard = getattr(preprocessor, "_step_locks_guard", None)
        with guard if guard is not None else nullcontext():
            unconfirmed_writes = frozenset(getattr(preprocessor, "_unconfirmed_writes", ()))
        for row in rows:
            if read_deadline is not None and time.monotonic() >= read_deadline:
                raise TimeoutError("preprocessing status read deadline")
            git_common_dir, is_worktree = ((None, None) if light_status else
                                           _project_git_identity(str(row["root"])))
            status_str = str(row["status"] or "queued")
            phase_str = "complete" if status_str == "complete" else str(row["phase"] or "inventory")
            try:
                phase_index = phases.index(phase_str) + 1
            except (ValueError, AttributeError):
                phase_index = total_phases if status_str == "complete" else 1

            counts = file_counts.get(str(row["root"]), (0, 0, 0, 0))
            total_files = int(counts[0] or 0)
            file_cards = min(total_files, int(counts[1] or 0))
            pending_stub_cards = pending_stub_counts.get(str(row["root"]), 0)
            unknown_cards = unknown_enrichment_counts.get(str(row["root"]), 0)
            terminal_cards = terminal_enrichment_counts.get(str(row["root"]), 0)
            effective_file_cards = max(0, file_cards - pending_stub_cards - unknown_cards - terminal_cards)
            hashed_files = min(total_files, int(counts[2] or 0))
            rag_files = min(total_files, int(counts[3] or 0))
            try:
                project_stats = json.loads(row["stats_json"] or "{}")
            except (TypeError, ValueError):
                project_stats = None
            stats_unreadable = not isinstance(project_stats, dict)
            # Per-file work may advance while a size exclusion still prevents
            # this inventory from certifying the entire project.
            size_gap = (isinstance(project_stats, dict) and bool(project_stats.get("inventory_size_gap"))
                        or row["last_error"] == "inventory_incomplete:oversized_file")
            inventory_incomplete = status_str == "complete" and (
                size_gap or (total_files > 0 and (hashed_files < total_files or file_cards < total_files))
            )
            if inventory_incomplete:
                # A restored status row cannot certify missing derived inventory.
                status_str, phase_str, phase_index = "stale", "inventory", 1

            source_count = source_counts.get(str(row["root"]), 0)
            ci_count = min(total_files, max(0, code_index_counts.get(str(row["root"]), 0)))
            det_count = 0
            if status_str != "complete" and phase_str != "complete":
                det_count = min(total_files, max(0, deterministic_counts.get(str(row["root"]), 0)))
            module_count = module_counts.get(str(row["root"]), 0)
            project_card_count = project_card_counts.get(str(row["root"]), 0)
            external_indexes = external_by_root.get(str(row["root"]), {})

            rag_workspace = (
                rag_workspace_stats.get(str(row["workspace"] or ""), {})
                if rag_workspace_stats is not None
                else None
            )
            rag_profile = rag_workspace.get("active_profile") if isinstance(rag_workspace, dict) else None
            rag_epoch = rag_workspace.get("route_epoch") if isinstance(rag_workspace, dict) else None
            rag_profile = rag_profile if rag_profile in ("legacy", "structural_e5") else None
            rag_epoch = rag_epoch if type(rag_epoch) is int and rag_epoch >= 0 else None
            coverage_observed = isinstance(rag_workspace, dict) and rag_workspace.get("coverage_observed") is True
            explicit_counts = isinstance(rag_workspace, dict) and any(
                field in rag_workspace
                for field in ("files", "chunked_files", "chunks", "read_uncertain_files")
            )
            # A selected store may explicitly be unavailable even while the
            # project has historical completed file_refs. Do not turn missing
            # measurements into an apparently empty current RAG index.
            rag_scope_known = isinstance(rag_workspace, dict) and not (
                rag_workspace.get("coverage_unknown") is True or rag_workspace.get("route_status") == "unavailable"
            ) and (coverage_observed or explicit_counts)
            def rag_count(field: str) -> int | None:
                if not rag_scope_known or rag_workspace is None:
                    return None
                if field not in rag_workspace:
                    return 0 if coverage_observed else None
                value = rag_workspace.get(field)
                return value if type(value) is int and value >= 0 else None
            rag_indexed_files = rag_count("files")
            rag_chunked_files = rag_count("chunked_files")
            rag_chunks = rag_count("chunks")
            rag_read_uncertain_files = rag_count("read_uncertain_files")
            rag_vector_chunks = rag_count("vector_chunks") if include_vector_coverage else None
            rag_empty_vector_chunks = rag_count("empty_chunks") if include_vector_coverage else None
            rag_coverage_state = (
                "unavailable" if isinstance(rag_workspace, dict) and rag_workspace.get("route_status") == "unavailable"
                else "available" if rag_scope_known and all(count is not None for count in (
                    rag_indexed_files, rag_chunked_files, rag_chunks, rag_read_uncertain_files))
                else "unknown"
            )
            rag_request = rag_requests.get(str(row["root"]))
            if rag_request is not None and rag_request.get("recorded_status") != "unknown":
                if rag_profile is None and rag_epoch is None:
                    rag_profile, rag_epoch = rag_request.get("active_profile"), rag_request.get("route_epoch")
                    if rag_profile == "structural_e5":
                        # No selected-store identity accompanied the measurements.
                        rag_indexed_files = rag_chunked_files = rag_chunks = rag_read_uncertain_files = None
                        rag_vector_chunks = rag_empty_vector_chunks = None
                        if rag_coverage_state != "unavailable":
                            rag_coverage_state = "unknown"
                elif (rag_profile, rag_epoch) != (rag_request.get("active_profile"), rag_request.get("route_epoch")):
                    # Route changed across the independent index/status reads.
                    rag_request = {"recorded_status": "unknown"}
                    rag_profile = rag_epoch = None
                    rag_indexed_files = rag_chunked_files = rag_chunks = rag_read_uncertain_files = None
                    rag_vector_chunks = rag_empty_vector_chunks = None
                    rag_coverage_state = "unknown"

            # Phase progress percentage
            if status_str == "complete":
                status_str = "complete"
                phase_str = "complete"
                phase_index = total_phases
                phase_pct = 100.0
                overall_progress = 100.0
            elif phase_str == "inventory":
                phase_pct = 100.0
                overall_progress = round((1.0 / total_phases) * 100, 1) if total_phases else 0.0
            elif phase_str == "hash" and total_files:
                phase_pct = _file_phase_percent(hashed_files, total_files)
                frac = phase_pct / 100.0
                overall_progress = (
                    round(min(100.0, max(0.0, ((phase_index - 1 + frac) / total_phases) * 100)), 1)
                    if total_phases
                    else 0.0
                )
            elif phase_str == "code_index" and total_files:
                phase_pct = _file_phase_percent(ci_count, total_files)
                frac = phase_pct / 100.0
                overall_progress = (
                    round(min(100.0, max(0.0, ((phase_index - 1 + frac) / total_phases) * 100)), 1)
                    if total_phases
                    else 0.0
                )
            elif phase_str == "deterministic" and total_files:
                phase_pct = _file_phase_percent(det_count, total_files)
                frac = phase_pct / 100.0
                overall_progress = (
                    round(min(100.0, max(0.0, ((phase_index - 1 + frac) / total_phases) * 100)), 1)
                    if total_phases
                    else 0.0
                )
            elif phase_str in {"serena", "serena_optional"}:
                ext_state = external_indexes.get("serena", {}).get("status", "")
                phase_pct = 100.0 if ext_state in {"ready", "unavailable", "degraded"} else 25.0
                frac = phase_pct / 100.0
                overall_progress = (
                    round(min(100.0, max(0.0, ((phase_index - 1 + frac) / total_phases) * 100)), 1)
                    if total_phases
                    else 0.0
                )
            elif phase_str == "lexical" and total_files:
                phase_pct = _file_phase_percent(source_count, total_files)
                frac = phase_pct / 100.0
                overall_progress = (
                    round(min(100.0, max(0.0, ((phase_index - 1 + frac) / total_phases) * 100)), 1)
                    if total_phases
                    else 0.0
                )
            elif phase_str == "rag" and total_files:
                phase_pct = _file_phase_percent(rag_files, total_files)
                frac = phase_pct / 100.0
                overall_progress = (
                    round(min(100.0, max(0.0, ((phase_index - 1 + frac) / total_phases) * 100)), 1)
                    if total_phases
                    else 0.0
                )
            elif phase_str == "files" and total_files:
                phase_pct = _file_phase_percent(effective_file_cards, total_files)
                frac = phase_pct / 100.0
                overall_progress = (
                    round(min(100.0, max(0.0, ((phase_index - 1 + frac) / total_phases) * 100)), 1)
                    if total_phases
                    else 0.0
                )
            elif phase_str == "modules":
                phase_pct = (
                    round(min(100.0, (module_count / max(1, module_count + 1)) * 100), 1)
                    if module_count
                    else 50.0
                )
                frac = phase_pct / 100.0
                overall_progress = (
                    round(min(100.0, max(0.0, ((phase_index - 1 + frac) / total_phases) * 100)), 1)
                    if total_phases
                    else 0.0
                )
            elif phase_str == "project":
                phase_pct = 100.0 if project_card_count else 50.0
                frac = phase_pct / 100.0
                overall_progress = (
                    round(min(100.0, max(0.0, ((phase_index - 1 + frac) / total_phases) * 100)), 1)
                    if total_phases
                    else 0.0
                )
            elif phase_str == "hot_queries":
                phase_pct = 75.0
                frac = phase_pct / 100.0
                overall_progress = (
                    round(min(100.0, max(0.0, ((phase_index - 1 + frac) / total_phases) * 100)), 1)
                    if total_phases
                    else 0.0
                )
            else:
                phase_pct = 0.0
                overall_progress = 0.0

            if hasattr(preprocessor, "calculate_overall_progress"):
                overall_progress = preprocessor.calculate_overall_progress(
                    phase_str, phase_pct, status_str == "complete"
                )

            observed_progress = _observed_file_progress(
                phase_str, total_files, hashed=hashed_files,
                code_indexed=code_index_counts.get(str(row["root"]), 0) if code_index_known else None,
                deterministic=(deterministic_counts.get(str(row["root"]), 0)
                               if deterministic_known and str(row["root"]) in incomplete_roots else None),
                lexical=source_count, rag_synced=rag_files, usable_cards=effective_file_cards,
            )

            speed_str, eta_str, progress_age_seconds = calculate_speed_and_eta(
                root=str(row["root"]),
                status_str=status_str,
                phase_str=phase_str,
                phase_pct=phase_pct,
                total_files=total_files,
                effective_file_cards=effective_file_cards,
                rag_files=rag_files,
                hashed_files=hashed_files,
                ci_count=ci_count,
                det_count=det_count,
                source_count=source_count,
                external_indexes=external_indexes,
                speed_tracker=getattr(preprocessor, "_speed_tracker", {}),
                stats_lock=getattr(preprocessor, "_stats_lock", None),
                row_updated_at=None,  # status heartbeat is not measured progress
                phase_progress_counts=observed_progress,
            )

            (
                is_waiting_row,
                waiting_reason,
                active_detail,
                retry_after_val,
                is_paused_row,
            ) = format_status_details(
                row=row,
                status_str=status_str,
                phase_str=phase_str,
                phase_pct=phase_pct,
                overall_progress=overall_progress,
                total_files=total_files,
                effective_file_cards=effective_file_cards,
                pending_stub_cards=pending_stub_cards,
                rag_files=rag_files,
                hashed_files=hashed_files,
                ci_count=ci_count,
                det_count=det_count,
                source_count=source_count,
                module_count=module_count,
                external_indexes=external_indexes,
                background_gpu=background_gpu,
                bg_allowed=bg_allowed,
                project_limit=project_limit,
                background_model_ready=background_model_ready,
                phase_progress_counts=observed_progress,
            )

            inventory_blocked = str(row["last_error"] or "").startswith("inventory_incomplete:")
            if inventory_blocked:
                reasons = str(row["last_error"]).partition(":")[2]
                action = ("automatic retry scheduled" if retry_after_val > 0 and not is_paused_row
                          else "check limits and refresh preprocessing")
                waiting_reason = active_detail = f"Inventory incomplete ({reasons}); {action}"
                speed_str, eta_str = "idle", "—"
            elif inventory_incomplete:
                waiting_reason = active_detail = "Index inventory is incomplete; refresh preprocessing"
                speed_str, eta_str = "idle", "—"

            if unknown_cards:
                notice = f"{unknown_cards} card enrichment outcomes unknown"
                if status_str == "complete":
                    waiting_reason = f"{waiting_reason}; {notice}"
                active_detail += f" · {notice}"

            if terminal_cards:
                notice = f"{terminal_cards} card enrichments failed without automatic retry"
                waiting_reason = f"{waiting_reason}; {notice}"
                active_detail += f" · {notice}"

            enrichment_state = _file_card_enrichment_state(pending_stub_cards, unknown_cards, terminal_cards)
            if isinstance(project_stats, dict):
                changed_paths = project_stats.pop("changed_paths", None)
                if isinstance(changed_paths, list):
                    project_stats["changed_paths_count"] = len(changed_paths)
                stored_error_class = project_stats.pop("last_error_class", None)
                stored_error_code = project_stats.pop("last_error_code", None)
                stored_error_at = project_stats.pop("last_error_at", None)
                stored_failure_details = project_stats.pop("last_failure_details", None)
                project_stats.pop("last_error", None)
                project_stats.pop("last_error_short", None)
            else:
                project_stats = {}
                stored_error_class = None
                stored_error_code = None
                stored_error_at = None
                stored_failure_details = None

            has_error = bool(row["last_error"]) and status_str in {"error", "waiting"}
            failure_details = _safe_nomic_failure_details(stored_failure_details) if has_error else None
            error_class = _safe_error_class(stored_error_class) if has_error else None
            error_code = ((row["last_error"] if row["last_error"] in {
                               "project_cleanup_pending", "code_index_budget_limited", "project_root_missing",
                               "checkpoint_outcome_unknown"
                           }
                           else _safe_error_class(stored_error_code)) if has_error else None)
            if has_error and row["last_error"] == "code_index_batch_failed:TimeoutError":
                error_code = "code_index_timeout"
            if inventory_incomplete or inventory_blocked:
                error_code = "inventory_incomplete"
            error_age_seconds = _error_age_seconds(stored_error_at, time.time()) if has_error else None
            if inventory_blocked:
                # The inventory worker writes a limit marker directly. Any
                # exception metadata left in stats belongs to an earlier step.
                error_class = error_age_seconds = None

            progress_index_known = not ((phase_str == "code_index" and not code_index_known)
                                        or (phase_str == "deterministic" and not deterministic_known))
            recorded_progress = ({
                "recorded_status": row["status"], "recorded_phase": phase_str,
                "recorded_overall_progress_pct": overall_progress if progress_index_known else None,
                "recorded_phase_progress_pct": phase_pct if progress_index_known else None,
                "recorded_phase_progress_counts": observed_progress,
            } if light_status else {})
            root_available = None if light_status else project_directory_available(row["root"])
            metadata_only = (None if light_status else
                _metadata_only_worktree_alias(str(row["root"]))
                if root_available is True and not is_worktree else False
            )
            if root_available is False:
                status_str, phase_str = "missing", "inventory"
                phase_index, phase_pct, overall_progress = 1, 0.0, 0.0
                waiting_reason = active_detail = "Project folder is unavailable"
                is_paused_row, is_waiting_row = bool(row["paused"]), False
                speed_str, eta_str = "idle", "—"
            elif root_available is None:
                status_str, phase_str = "unavailable", "inventory"
                phase_index, phase_pct, overall_progress = 1, 0.0, 0.0
                waiting_reason = active_detail = (
                    "Project folder check deferred" if light_status else "Project folder could not be inspected"
                )
                is_paused_row, is_waiting_row = bool(row["paused"]), False
                speed_str, eta_str = "idle", "—"
            elif metadata_only is None:
                status_str, phase_str = "unavailable", "inventory"
                phase_index, phase_pct, overall_progress = 1, 0.0, 0.0
                waiting_reason = active_detail = "Worktree folder could not be inspected"
                is_paused_row, is_waiting_row = bool(row["paused"]), False
                speed_str, eta_str = "idle", "—"
            elif metadata_only:
                status_str, phase_str = "stale", "inventory"
                phase_index, phase_pct, overall_progress = 1, 0.0, 0.0
                waiting_reason = active_detail = "Worktree folder contains only metadata; checkout is unavailable"
                is_paused_row, is_waiting_row = bool(row["paused"]), False
                speed_str, eta_str = "idle", "—"
            elif str(row["root"]) in unconfirmed_writes:
                # The durable pause may itself have failed. Report the live
                # admission fence rather than presenting the old row as runnable.
                status_str = "error"
                is_paused_row, is_waiting_row = True, False
                error_code = "write_outcome_unknown"
                error_class = "WriteOutcomeUnknown"
                waiting_reason = active_detail = "Index write outcome is unconfirmed"
                speed_str, eta_str = "idle", "—"

            if (stats_unreadable and root_available is True and not metadata_only
                    and row["last_error"] != "project_cleanup_pending"):
                # A corrupt checkpoint cannot certify readiness or safe replay.
                status_str = "error"
                is_paused_row, is_waiting_row = bool(row["paused"]), False
                error_code, error_class = "project_stats_unreadable", None
                waiting_reason = active_detail = "Project checkpoint could not be inspected"
                speed_str, eta_str = "idle", "—"

            retry_state_valid = _retry_timestamp(row["retry_after"]) is not None
            if (not retry_state_valid and root_available is True and not metadata_only
                    and row["last_error"] != "project_cleanup_pending"):
                # One damaged retry timestamp must not break the entire inventory
                # or present this project as complete or safely retryable.
                status_str = "error"
                is_paused_row, is_waiting_row = bool(row["paused"]), False
                error_code, error_class = "project_retry_state_unreadable", None
                waiting_reason = active_detail = "Project retry state could not be inspected"
                speed_str, eta_str = "idle", "—"

            # Only known codes may supply public detail. Never expose the raw
            # exception or override a more specific root/checkpoint diagnosis.
            if phase_str == "project" and status_str in {"error", "waiting"} and error_code in _PROJECT_FAILURE_DETAILS:
                waiting_reason = active_detail = _PROJECT_FAILURE_DETAILS[error_code]
            elif status_str == "waiting" and not is_paused_row:
                # A due row can lose its slot while retaining the last denial.
                # Neither the stored error nor this read probes current capacity.
                cause = None
                if phase_str in {"serena", "serena_optional"} and error_code == "external_index_background_deferred":
                    cause = "background scheduler"
                elif phase_str == "rag" and error_code == "gpu_reserved":
                    cause = "GPU admission"
                if cause:
                    label = "RAG" if phase_str == "rag" else "Serena"
                    waiting_reason = active_detail = (
                        f"{label} indexing deferred by {cause}" if retry_after_val > status_sampled_at
                        else f"Waiting for preprocessing slot (max {project_limit}) · last attempt deferred by {cause}"
                    )

            # Root availability and metadata-only worktree checks can replace
            # the persisted status. Recompute the public lifecycle projection
            # after those overrides so stale/missing roots cannot stay "complete".
            projected_status = _projected_preprocess_status(status_str, enrichment_state)

            if metadata_only:
                content_state = "metadata_only_alias"
            elif root_available is not True or metadata_only is None:
                content_state = "unavailable"
            elif status_str == "complete" and total_files == 0:
                content_state = "empty"
            elif (status_str == "complete" and total_files > 0
                  and hashed_files == total_files and file_cards == total_files):
                content_state = "indexed"
            else:
                content_state = "pending"

            content_coverage = _passive_content_coverage(
                row, root_available, metadata_only, status_str, inventory_observations,
                checkpoint_readable=not stats_unreadable and not size_gap,
            )
            measured = observed_progress if root_available is True and not metadata_only and not stats_unreadable else None
            if root_available is not True or metadata_only:
                progress_age_seconds = None
            no_step = {"state": "idle" if activity_observed else "unknown", "phase": None,
                       "admission_lane": None, "started_at": None, "age_seconds": None}
            step = activity_rows.get(str(row["root"]), no_step) if isinstance(activity_rows, dict) else no_step
            projects.append({
                "root": row["root"], "project": Path(row["root"]).name, "workspace": row["workspace"],
                "root_available": root_available,
                **({"filesystem_identity_state": "deferred", **recorded_progress} if light_status else {}),
                "content_state": content_state, "content_ready": content_state == "indexed",
                "content_coverage": content_coverage,
                **({"inventory_size_gap": True} if size_gap else {}),
                "git_common_dir": git_common_dir, "is_worktree": is_worktree,
                "status": projected_status, "index_status": status_str, "phase": phase_str,
                "paused": is_paused_row, "waiting": is_waiting_row or projected_status == "waiting",
                "error_class": error_class, "error_code": error_code, "error_age_seconds": error_age_seconds,
                "failure_details": failure_details,
                # A skipped folder probe cannot establish an access failure.
                "recovery_action": _project_recovery_action(
                    "unknown" if light_status else status_str, is_paused_row, error_code, unknown_cards, terminal_cards,
                    retry_after_val if has_error else 0),
                "retry_after": retry_after_val if retry_state_valid else None, "waiting_reason": waiting_reason,
                "retry_in_seconds": _delay_seconds(row["retry_after"], status_sampled_at),
                "updated_at": _wall_timestamp(row["updated_at"]),
                "next_check_at": _wall_timestamp(row["next_check_at"]),
                "next_check_in_seconds": _delay_seconds(row["next_check_at"], status_sampled_at),
                "step_activity": step,
                "active_detail": active_detail,
                "phase_index": phase_index, "total_phases": total_phases,
                "phase_progress_pct": phase_pct if projected_status == status_str and (
                    status_str == "complete" or (measured is not None and total_files > 0)
                ) else None,
                "overall_progress_pct": overall_progress if not light_status and projected_status == status_str else None,
                **({"index_progress_pct": overall_progress} if projected_status != status_str else {}),
                "phase_progress_measured": projected_status == status_str and (
                    status_str == "complete" or (measured is not None and total_files > 0)),
                "phase_progress_counts": measured,
                "speed_str": speed_str, "eta_str": eta_str, "last_complete_at": row["last_complete_at"],
                "progress_age_seconds": round(progress_age_seconds, 1) if progress_age_seconds is not None else None,
                "files": total_files, "file_cards": file_cards, "hashed_files": hashed_files, "rag_files": rag_files,
                "rag_indexed_files": rag_indexed_files,
                "rag_chunked_files": rag_chunked_files, "rag_chunks": rag_chunks,
                "rag_read_uncertain_files": rag_read_uncertain_files,
                "rag_coverage_state": rag_coverage_state,
                "rag_vector_chunks": rag_vector_chunks, "rag_empty_vector_chunks": rag_empty_vector_chunks,
                "rag_vector_coverage_scope": "workspace" if include_vector_coverage else None,
                "rag_vector_coverage_state": ("not_requested" if not include_vector_coverage else
                    "measured" if rag_vector_chunks is not None and rag_empty_vector_chunks is not None else "unknown"),
                "rag_active_profile": rag_profile, "rag_route_epoch": rag_epoch,
                "rag_route_request": rag_request,
                "lexical_files": source_count,
                "deterministic_files": det_count if status_str != "complete" and deterministic_known else None,
                "module_cards": module_count, "project_cards": project_card_count,
                **({"business_logic_progress": _business_progress_for_project(
                    str(row["root"]), business_card_observations,
                    root_available=root_available, metadata_only=metadata_only,
                )} if business_card_observations is not None else {}),
                "pending_stub_cards": pending_stub_cards,
                "pending_file_card_enrichment": pending_stub_cards,
                "failed_file_card_enrichment": failed_enrichment_counts.get(str(row["root"]), 0),
                "unknown_file_card_enrichment": unknown_cards,
                "terminal_file_card_enrichment": terminal_cards,
                "file_card_enrichment_state": enrichment_state,
                "file_card_failure_reasons": card_failure_reasons.get(str(row["root"]), {}),
                "code_index_files": ci_count if code_index_known else None,
                "code_index_coverage": {
                    "complete": False, "scope": "demand_indexed_files",
                    "indexed_files": ci_count if code_index_known else None, "project_files": total_files,
                },
                "stats": project_stats, "external_indexes": external_indexes,
            })

    is_paused = (
        preprocessor._paused.is_set()
        if hasattr(preprocessor, "_paused") and hasattr(preprocessor._paused, "is_set")
        else False
    )
    enabled = getattr(preprocessor, "enabled", True)
    global_diagnostic = format_global_diagnostic(
        enabled=enabled,
        is_paused=is_paused or mode_paused,
        projects=projects,
        bg_allowed=bg_allowed,
        executing_projects=(sum(p["step_activity"]["state"] == "executing" for p in projects)
                            if activity_observed else None),
    )
    if getattr(preprocessor, "_startup_repair_unconfirmed", False):
        global_diagnostic = "Preprocessing startup recovery is unconfirmed. Restore state storage and resume all projects."
    route_reader = "recorded_preprocessing_route_error" if light_status else "preprocessing_route_error"
    route_error_reader = getattr(getattr(preprocessor, "background_gpu", None), route_reader, None)
    route_error = route_error_reader() if callable(route_error_reader) else None
    if (not isinstance(route_error, str)
            or route_error not in {"registered_preprocessing_cpu_route_unavailable", "basalt_mini_request_unsupported"}):
        route_error = None
    if route_error:
        for project in projects:
            if project.get("waiting_reason") == "Waiting for preprocessing model or resources" and not project.get("paused"):
                project["preprocessing_route_error"] = route_error
    if (route_error == "registered_preprocessing_cpu_route_unavailable" and enabled
            and not (is_paused or mode_paused) and bg_allowed
            and any(p.get("waiting_reason") == "Waiting for preprocessing model or resources" for p in projects)
            and (global_diagnostic == "Background preprocessing is waiting for worker or model resources."
                 or global_diagnostic == "Waiting for preprocessing model or resources")):
        global_diagnostic = "Registered preprocessing CPU route unavailable. Check configured model files and isolated port."
    if route_error == "basalt_mini_request_unsupported" and enabled and not (is_paused or mode_paused):
        global_diagnostic += " Configured MiniCPM supports plain text only; structured preprocessing synthesis is disabled."
    status_counts: dict[str, int] = {}
    for project in projects:
        status = project["status"]
        status_counts[status] = status_counts.get(status, 0) + 1
    stale_count = status_counts.get("stale", 0)
    if stale_count and "metadata" not in global_diagnostic:
        global_diagnostic += f" {stale_count} registered worktree folder(s) contain only metadata."

    reuse_rate_fn = getattr(preprocessor, "ingestion_reuse_rate", None) if include_global_metrics else None
    reuse_rate = (reuse_rate_fn() if callable(reuse_rate_fn) else 0.0) if include_global_metrics else None

    maintenance_reader = getattr(preprocessor, "storage_maintenance_status", None) if include_global_metrics else None
    try:
        maintenance = _storage_maintenance_projection(maintenance_reader()) if callable(maintenance_reader) else None
    except (AttributeError, RuntimeError, TypeError, ValueError):
        maintenance = None

    res = {
        "success": True, "enabled": enabled, "paused": is_paused or mode_paused,
        **({"storage_maintenance": maintenance} if maintenance is not None else {}),
        "phases": list(phases), "projects": projects, "status_counts": status_counts,
        "rag_coverage_deferred": rag_coverage_deferred,
        "snapshot_at": status_sampled_at,
        "max_preprocessing_projects": project_limit,
        "activity_snapshot": {
            "state": "observed" if activity_observed else "unknown",
            "sampled_at": activity.get("sampled_at") if activity_observed and isinstance(activity, dict) else None,
            "executing_projects": sum(p["step_activity"]["state"] == "executing" for p in projects) if activity_observed else None,
            "reserved_projects": sum(p["step_activity"]["state"] == "reserved" for p in projects) if activity_observed else None,
        },
        "queue_summary": {
            "scope": "single_project" if root is not None else "all_registered",
            "registered_projects": len(projects),
            "queued_projects": sum(p["status"] == "queued" and not p["paused"] for p in projects),
            "running_slots": sum(p["status"] == "running" and not p["paused"] for p in projects),
            "waiting_projects": sum(p["status"] == "waiting" and not p["paused"] for p in projects),
            "waiting_indicator_projects": sum(bool(p["waiting"]) for p in projects),
            "paused_projects": sum(bool(p["paused"]) for p in projects),
            "error_projects": status_counts.get("error", 0),
            "retry_cooldown_projects": sum(not p["paused"] and (p["retry_in_seconds"] or 0) > 0 for p in projects),
            "recheck_scheduled_projects": sum(not p["paused"] and (p["next_check_in_seconds"] or 0) > 0 for p in projects),
        },
        "registered_content_summary": _registered_content_summary(
            projects, scope="page" if selected_roots is not None else "single_project" if root is not None else "all_registered",
        ),
        # Legacy readiness is a checkpoint/pointer diagnostic, not measured
        # current source/link coverage. Existing clients retain that meaning.
        "legacy_content_ready_scope": "checkpoint_and_card_pointer_only",
        "scheduler_background_allowed": scheduler_background_allowed,
        "preprocessing_route_error": route_error,
        "cpu_background_allowed": bool(enabled and not is_paused and bg_allowed),
        "global_diagnostic": global_diagnostic,
        "content_ready_projects": sum(bool(project["content_ready"]) for project in projects),
        "empty_projects": sum(project["content_state"] == "empty" for project in projects),
        "metadata_only_aliases": sum(project["content_state"] == "metadata_only_alias" for project in projects),
        "ingestion_reuse_rate": reuse_rate,
    }
    if selected_roots is None:
        status_cache[key] = {"time": time.monotonic(), "data": dict(res), "mode_paused": mode_paused}
    return res
