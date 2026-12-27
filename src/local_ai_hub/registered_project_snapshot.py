"""Bounded read-only registered-project metadata for global desktop summaries."""
from __future__ import annotations

import hashlib
import json
import math
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_REGISTRY_OFFSET = (1 << 31) - 1


@dataclass(frozen=True, slots=True)
class RegisteredProjectRow:
    root: str
    registered_at: float


@dataclass(frozen=True, slots=True)
class RegisteredProjectSnapshot:
    registered_count: int | None
    rows: tuple[RegisteredProjectRow, ...]
    complete: bool
    revision: str | None
    invalid_count: int = 0


def registered_project_record(root: Any, epoch: Any) -> tuple[RegisteredProjectRow, bytes] | None:
    """Validate the same persisted registration for live and offline readers."""
    if not (type(root) is str and root and root == root.strip() and len(root) <= 4096
            and not any(ord(ch) < 32 for ch in root) and Path(root).is_absolute()
            and type(epoch) in (int, float) and math.isfinite(epoch) and epoch > 0):
        return None
    try:
        encoded = json.dumps([root, float(epoch)], ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (UnicodeError, ValueError):
        return None
    return RegisteredProjectRow(root, float(epoch)), encoded


def registered_project_roots(preprocessor: Any, *, deadline: float, count_partial: bool = True) -> RegisteredProjectSnapshot:
    """One existing WAL read snapshot; only registrations, never source/status scans."""
    rows: list[RegisteredProjectRow] = []
    count = None
    observed = invalid = 0
    digest = hashlib.sha256()
    if preprocessor is None or time.monotonic() >= deadline:
        return RegisteredProjectSnapshot(None, (), False, None)
    try:
        with closing(preprocessor._read_connection(deadline=deadline)) as con:
            # Catalog consumers report known totals even on partial reads.
            # Page consumers reject incomplete snapshots and can defer counting.
            if count_partial:
                count = con.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
                if type(count) is not int or count < 0:
                    return RegisteredProjectSnapshot(None, (), False, None)
            for record in con.execute("SELECT root,registered_at FROM projects ORDER BY root"):
                if time.monotonic() >= deadline:
                    break
                observed += 1
                validated = registered_project_record(record[0], record[1])
                if validated is None:
                    invalid += 1
                    continue
                row, encoded = validated
                digest.update(encoded + b"\n")
                rows.append(row)
            else:
                # A deadline break or interrupted cursor cannot establish a total.
                if count is None:
                    count = observed
    except Exception:
        return RegisteredProjectSnapshot(count, tuple(rows), False, None, invalid)
    # Invalid registrations cannot be returned as roots, but do not prevent
    # paging the valid registrations after a complete registry observation.
    complete = count == observed and len({row.root for row in rows}) == len(rows) and time.monotonic() < deadline
    # This hashes only the small current registration metadata, never a repo
    # or plan's content. A different registration epoch invalidates paging.
    revision = None
    if complete:
        digest.update(str(invalid).encode("ascii"))
        revision = digest.hexdigest()
    return RegisteredProjectSnapshot(count, tuple(rows), complete, revision, invalid)
