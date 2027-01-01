"""Source observations for bounded graph pages, independent of edge pagination."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import stat
from typing import Any

from .code_index_constants import _PARSER_ANALYZER_VERSION


_MAX_PATHS = 64


def edge_metadata(
    con: sqlite3.Connection, root: str, page: list[sqlite3.Row], *, path: str | None = None,
) -> dict[str, sqlite3.Row]:
    """Capture file metadata in the same SQLite snapshot as the edges."""
    paths = [path] if path else list(dict.fromkeys(str(row["path"]) for row in page))[:_MAX_PATHS]
    if not paths:
        return {}
    slots = ",".join("?" for _ in paths)
    return {row["path"]: row for row in con.execute(
        f"SELECT mtime_ns,size_bytes,content_hash,analyzer_version,path FROM files "
        f"WHERE root=? AND path IN ({slots})", (root, *paths),
    )}


def annotate_edges(
    result: dict[str, Any], root: str, items: list[dict[str, Any]], metadata: dict[str, sqlite3.Row],
) -> None:
    """Check returned paths only. Never infer absence of current, unindexed edges."""
    paths = list(dict.fromkeys(row["path"] for row in items))
    base = Path(root)
    stale = checked = 0
    for path in paths[:_MAX_PATHS]:
        row = metadata.get(path)
        if row is None:
            continue
        if row["analyzer_version"] != _PARSER_ANALYZER_VERSION:
            stale += 1
            continue
        try:
            if Path(path).anchor or ".." in Path(path).parts:
                continue
            target = (base / path).resolve()
            if not target.is_relative_to(base):
                continue
            current = target.stat()
        except (FileNotFoundError, NotADirectoryError):
            stale += 1
            continue
        except (OSError, RuntimeError, ValueError):
            continue
        if row["mtime_ns"] is None or row["size_bytes"] is None:
            continue
        if (not stat.S_ISREG(current.st_mode) or row["mtime_ns"] != current.st_mtime_ns
                or row["size_bytes"] != current.st_size):
            stale += 1
        else:
            checked += 1
    unknown = len(paths) - checked - stale
    status = ("no_candidates" if not paths else "stale_candidates" if stale else
              "verification_incomplete" if unknown else "stat_current_candidates")
    result["freshness"] = {
        "status": status, "scope": "indexed_edge_page", "verification": "mtime_ns_and_size",
        "checked_paths": checked + stale, "stale_path_count": stale, "unknown_path_count": unknown,
        "complete": False,
    }
    # The compact relation projection preserves coverage even when trimming freshness.
    result["coverage"]["freshness_status"] = status
    if stale:
        result["stale"] = True
    if not paths or stale or unknown:
        result["coverage"]["complete"] = False
