"""Read-only sampled code-index freshness witness. Output contains local paths."""
from __future__ import annotations

import argparse
import hashlib
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from local_ai_hub.json_utils import dumps
from local_ai_hub.preprocess_status import _metadata_only_worktree_alias, project_directory_available


def audit(project_database: Path, index_database: Path, *, seconds: float = 45,
          max_bytes: int = 2_000_000) -> list[dict]:
    deadline = time.monotonic() + seconds
    projects_uri = project_database.resolve(strict=True).as_uri() + "?mode=ro"
    index_uri = index_database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(projects_uri, uri=True, timeout=1)) as projects, \
            closing(sqlite3.connect(index_uri, uri=True, timeout=1)) as index:
        roots = projects.execute("SELECT root,status FROM projects ORDER BY root").fetchall()
        results = []
        for root, status in roots:
            row = {"root": root, "status": status}
            results.append(row)
            if time.monotonic() >= deadline:
                row["sample"] = "budget_exhausted"
                continue
            if project_directory_available(root) is not True or _metadata_only_worktree_alias(root) is not False:
                row["sample"] = "directory_unavailable_or_metadata_only"
                continue
            index.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            try:
                sample = index.execute(
                    "SELECT path,content_hash FROM files WHERE root=? ORDER BY path LIMIT 1", (root,)
                ).fetchone()
                if sample is None:
                    row["sample"] = "no_indexed_file"
                    continue
                base = Path(root).resolve()
                target = (base / sample[0]).resolve()
                if not target.is_relative_to(base):
                    row["sample"] = "outside_root"
                    continue
                row["path"] = sample[0]
                if not target.is_file():
                    row["sample"] = "file_missing_or_unknown"
                    continue
                if target.stat().st_size > max_bytes:
                    row["sample"] = "over_read_bound"
                    continue
                with target.open("rb") as source:
                    data = source.read(max_bytes + 1)
                if len(data) > max_bytes:
                    row["sample"] = "over_read_bound"
                elif not sample[1]:
                    row["sample"] = "missing_index_hash"
                else:
                    row["sample"] = "hash_matches" if hashlib.sha256(data).hexdigest() == sample[1] else "hash_differs"
            except (OSError, sqlite3.Error, ValueError) as exc:
                row["sample"] = "unconfirmed"
                row["error_type"] = type(exc).__name__
            finally:
                index.set_progress_handler(None, 0)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_database", type=Path)
    parser.add_argument("index_database", type=Path)
    args = parser.parse_args()
    print(dumps(audit(args.project_database, args.index_database)))


if __name__ == "__main__":
    main()
