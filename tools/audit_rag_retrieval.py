"""Read-only lexical RAG retrieval witness for registered projects.

Does not call embeddings, rerankers, HTTP or indexing. Output contains local
root paths and should be kept outside Git.
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from local_ai_hub.json_utils import dumps
from local_ai_hub.preprocess_status import _metadata_only_worktree_alias, project_directory_available
from local_ai_hub.rag_search import RAGSearchMixin


class _ReadOnlySearch(RAGSearchMixin):
    def __init__(self, database: Path):
        self.uri = database.resolve(strict=True).as_uri() + "?mode=ro"

    def _connect(self):
        return sqlite3.connect(self.uri, uri=True, timeout=1)


def audit(project_database: Path, rag_database: Path, *, seconds: float = 45, root: str | None = None) -> list[dict]:
    deadline = time.monotonic() + seconds
    uri = project_database.resolve(strict=True).as_uri() + "?mode=ro"
    search = _ReadOnlySearch(rag_database)
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as projects:
        roots = projects.execute(
            "SELECT root,status,phase FROM projects WHERE root=? ORDER BY root" if root is not None
            else "SELECT root,status,phase FROM projects ORDER BY root",
            (root,) if root is not None else (),
        ).fetchall()
    results = []
    with closing(search._connect()) as con:
        for root, status, phase in roots:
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
            limit = min(deadline, time.monotonic() + 0.75)
            con.set_progress_handler(lambda: int(time.monotonic() >= limit), 1000)
            try:
                sample = con.execute("""
                    SELECT o.workspace,o.path,substr(c.text,1,4096)
                    FROM project_file_owners o JOIN chunks c
                    ON c.workspace=o.workspace AND c.path=o.path
                    WHERE o.root=? AND length(c.text)>0 LIMIT 1
                """, (root,)).fetchone()
                if not sample:
                    row["retrieval"] = "no_owned_chunks"
                    continue
                terms = re.findall(r"(?<!\w)[A-Za-z][A-Za-z0-9]{7,}(?!\w)", sample[2] or "")
                if not terms:
                    # A published document may contain only short or non-English
                    # words. Use a Unicode word rather than skipping that root.
                    terms = re.findall(r"[^\W\d_][^\W_]{2,}", sample[2] or "", flags=re.UNICODE)
                if not terms:
                    row["retrieval"] = "no_query_term"
                    continue
                term = max(terms, key=len)[:80]
                found = search._search_fts_candidates(
                    term, sample[0], limit=3, scope_path=sample[1], deadline=limit,
                )
                matches = [item for item in found["candidates"] if item["path"] == sample[1]]
                row["retrieval"] = "retrieved" if matches else found["status"]
                row["matches"] = len(matches)
            except (sqlite3.Error, TimeoutError) as exc:
                row["retrieval"] = "query_unconfirmed"
                row["error_type"] = type(exc).__name__
            finally:
                con.set_progress_handler(None, 0)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_database", type=Path)
    parser.add_argument("rag_database", type=Path)
    parser.add_argument("--root", help="Check one exact registered root")
    args = parser.parse_args()
    print(dumps(audit(args.project_database, args.rag_database, root=args.root)))


if __name__ == "__main__":
    main()
