"""Read-only, bounded lexical retrieval witness for registered projects.

Print JSON to stdout. This checks published source FTS, not semantic RAG or
completion of every indexing phase. Redirect output to an ignored local path.
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from local_ai_hub.preprocess_indexes import PreprocessIndexesMixin
from local_ai_hub.preprocess_lexical import has_canonical_shared_fts
from local_ai_hub.preprocess_status import _metadata_only_worktree_alias, project_directory_available
from local_ai_hub.json_utils import dumps


def audit(database: Path, *, seconds: float = 45, root: str | None = None) -> list[dict]:
    deadline = time.monotonic() + seconds
    with closing(sqlite3.connect(database.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
        if not has_canonical_shared_fts(con):
            raise RuntimeError("Canonical shared source FTS is unavailable")
        projects = con.execute(
            "SELECT root,status,phase FROM projects WHERE root=? ORDER BY root" if root is not None
            else "SELECT root,status,phase FROM projects ORDER BY root",
            (root,) if root is not None else (),
        ).fetchall()
        results = []
        for root, status, phase in projects:
            row = {"root": root, "status": status, "phase": phase}
            results.append(row)
            if project_directory_available(root) is not True:
                row["retrieval"] = "directory_missing_or_unknown"
                continue
            if _metadata_only_worktree_alias(root) is not False:
                row["retrieval"] = "metadata_only_or_unknown"
                continue
            if time.monotonic() >= deadline:
                row["retrieval"] = "budget_exhausted"
                continue
            sample_deadline = min(deadline, time.monotonic() + 0.75)
            con.set_progress_handler(lambda: int(time.monotonic() > sample_deadline), 1000)
            try:
                sample = con.execute("""
                    SELECT b.path,substr(d.content,1,4096) FROM source_fts_bindings b
                    JOIN source_fts_documents d ON d.id=b.document_id
                    JOIN file_refs f ON f.root=b.root AND f.path=b.path
                    JOIN source_index s ON s.root=f.root AND s.path=f.path AND s.content_hash=f.content_hash
                    WHERE b.root=? AND f.needs_hash=0 AND f.content_hash<>'' AND length(d.content)>0 LIMIT 1
                """, (root,)).fetchone()
            except sqlite3.Error as exc:
                row["retrieval"] = "query_unconfirmed"
                row["error_type"] = type(exc).__name__
                continue
            finally:
                con.set_progress_handler(None, 0)
            if not sample:
                row["retrieval"] = "no_published_source"
                continue
            terms = re.findall(r"[A-Za-z][A-Za-z0-9_]{7,}", sample[1] or "")
            if not terms:
                row["retrieval"] = "no_query_term"
                continue
            term = max(terms, key=len)[:80]
            query_deadline = min(deadline, time.monotonic() + 0.75)
            con.set_progress_handler(lambda: int(time.monotonic() > query_deadline), 1000)
            try:
                paths = PreprocessIndexesMixin._ranked_lexical_paths(None, con, root, '"' + term + '"', 3)
                row["retrieval"] = "retrieved" if paths else "no_match"
                row["matches"] = len(paths)
                row["sample_path_returned"] = sample[0] in paths
            except sqlite3.Error as exc:
                row["retrieval"] = "query_unconfirmed"
                row["error_type"] = type(exc).__name__
            finally:
                con.set_progress_handler(None, 0)
        return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--root", help="Check one exact registered root")
    args = parser.parse_args()
    print(dumps(audit(args.database, root=args.root)))


if __name__ == "__main__":
    main()
