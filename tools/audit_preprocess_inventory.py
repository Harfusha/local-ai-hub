"""Read-only inventory of registered preprocessing roots and file references."""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from local_ai_hub.preprocess_status import _metadata_only_worktree_alias, project_directory_available


def inventory(database: Path) -> list[dict]:
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute("""
            SELECT p.root,p.status,p.phase,COUNT(f.path),
                   SUM(CASE WHEN f.card_key IS NOT NULL AND f.card_key<>'' THEN 1 ELSE 0 END)
            FROM projects p LEFT JOIN file_refs f ON f.root=p.root
            GROUP BY p.root,p.status,p.phase ORDER BY p.root
        """).fetchall()
    result = []
    for root, status, phase, files, cards in rows:
        available = project_directory_available(root)
        metadata = _metadata_only_worktree_alias(root) if available is True else False
        result.append({"root": root, "status": status, "phase": phase,
                       "directory_available": available, "metadata_only_alias": metadata,
                       "file_references": files, "references_with_card_key": cards})
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    print(json.dumps(inventory(args.database), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
