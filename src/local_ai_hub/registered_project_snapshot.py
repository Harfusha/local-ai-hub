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

MAX_REGISTERED_ROOTS = 4096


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


def registered_project_roots(preprocessor: Any, *, deadline: float) -> RegisteredProjectSnapshot:
    """One existing WAL read snapshot; only registrations, never source/status scans."""
    rows: list[RegisteredProjectRow] = []
    count = None
    if preprocessor is None or time.monotonic() >= deadline:
        return RegisteredProjectSnapshot(None, (), False, None)
    try:
        with closing(preprocessor._read_connection(deadline=deadline)) as con:
            count = con.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            if type(count) is not int or count < 0:
                return RegisteredProjectSnapshot(None, (), False, None)
            for record in con.execute(
                "SELECT root,registered_at FROM projects ORDER BY root LIMIT ?", (MAX_REGISTERED_ROOTS,),
            ):
                if time.monotonic() >= deadline:
                    break
                root, epoch = record[0], record[1]
                if (type(root) is str and root and root == root.strip() and len(root) <= 4096
                        and not any(ord(ch) < 32 for ch in root) and Path(root).is_absolute()
                        and type(epoch) in (int, float) and math.isfinite(epoch) and epoch > 0):
                    rows.append(RegisteredProjectRow(root, float(epoch)))
    except Exception:
        return RegisteredProjectSnapshot(count, tuple(rows), False, None)
    complete = count == len(rows) and len({row.root for row in rows}) == len(rows) and time.monotonic() < deadline
    # This hashes only the small current registration metadata, never a repo
    # or plan's content. A different registration epoch invalidates paging.
    revision = None
    if complete:
        try:
            raw = json.dumps([(row.root, row.registered_at) for row in rows],
                             ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
            revision = hashlib.sha256(raw).hexdigest()
        except (UnicodeError, ValueError):
            complete = False
    return RegisteredProjectSnapshot(count, tuple(rows), complete, revision)
