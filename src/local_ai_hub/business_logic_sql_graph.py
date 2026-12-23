"""Resolve current, explicitly declared SQL foreign keys across indexed files."""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from .evidence import _evidence_path_under_root
from .preprocess_card_store import path_file_card_identity_matches
from .repo_knowledge_privacy import contains_private_project_data
from .source_business_sql import sql_constraint_evidence
from .source_business_sql_views import sql_view_evidence
from .source_slice import locate_source_quotes


def project_sql_graph(con: Any, root: str, *, deadline: float) -> dict[str, Any]:
    """Resolve declared foreign keys and simple view references in indexed SQL."""
    def unavailable(status: str) -> dict[str, Any]:
        return {"status": status, "relationships": [], "evidence": []}

    if con.execute("SELECT 1 FROM projects WHERE root=?", (root,)).fetchone() is None:
        return unavailable("project_unavailable")
    rows = con.execute(
        """SELECT f.path,f.content_hash,f.card_key,c.model FROM file_refs f
           LEFT JOIN content_cards c ON c.card_key=f.card_key
           WHERE f.root=? AND lower(f.path) LIKE '%.sql' ORDER BY f.path LIMIT 257""",
        (root,),
    ).fetchall()
    if len(rows) > 256:
        return unavailable("scan_limit")
    tables: dict[str, set[tuple[str, int, int, str]]] = {}
    views: dict[str, set[tuple[str, int, int, str]]] = {}
    keys: list[tuple[str, str, tuple[str, int, int, str]]] = []
    view_refs: list[tuple[str, str, tuple[str, int, int, str]]] = []
    sources: dict[tuple[str, int, int, str], dict[str, Any]] = {}
    stamps = []
    total_bytes = total_items = 0
    revision_rows = []
    for row in rows:
        if time.monotonic() >= deadline:
            return unavailable("scan_limit")
        path, digest = str(row["path"]), str(row["content_hash"])
        if not path_file_card_identity_matches(str(row["card_key"] or ""), digest,
                                               str(row["model"] or ""), root, path):
            return unavailable("source_unavailable")
        source = _evidence_path_under_root(root, path, strict=True)
        if source is None:
            return unavailable("source_unavailable")
        try:
            stat = source.stat()
            stamp = (stat.st_size, stat.st_mtime_ns)
            total_bytes += stat.st_size
            if stat.st_size > 256 * 1024 or total_bytes > 8 * 1024 * 1024:
                return unavailable("scan_limit")
            tables_in_file = sql_constraint_evidence(source, digest, 513, tables_only=True)
            keys_in_file = sql_constraint_evidence(source, digest, 513, relationships_only=True)
            views_in_file = sql_view_evidence(source, digest)
            if tables_in_file is None or keys_in_file is None or views_in_file is None:
                return unavailable("source_unavailable")
            items = [*tables_in_file, *keys_in_file, *views_in_file]
            total_items += len(items)
            if len(items) > 512 or total_items > 4096:
                return unavailable("scan_limit")
            if any(contains_private_project_data(item) for item in items):
                return unavailable("source_unavailable")
            for offset in range(0, len(items), 32):
                batch = items[offset:offset + 32]
                located = locate_source_quotes(root, path, [item["quote"] for item in batch],
                                               expected_file_sha256=digest,
                                               line_starts=[item["line_start"] for item in batch])
                matches = located.get("matches", [])
                if located.get("success") is not True or len(matches) != len(batch) or any(m is None for m in matches):
                    return unavailable("source_unavailable")
                for item, match in zip(batch, matches):
                    loc = (path, match["start_line"], match["end_line"], item["quote"])
                    sources[loc] = {"path": path, **match, "content_digest": digest, "quote": item["quote"]}
                    if item.get("source_kind") == "sql_table" and isinstance(item.get("title"), str):
                        tables.setdefault(item["title"], set()).add(loc)
                    elif item.get("source_kind") == "sql_foreign_key":
                        keys.append((item["source_entity"], item["target_entity"], loc))
                    elif item.get("source_kind") == "sql_view":
                        views.setdefault(item["title"], set()).add(loc)
                    elif item.get("source_kind") == "sql_view_reference":
                        view_refs.append((item["source_entity"], item["target_entity"], loc))
            stamps.append((source, stamp))
            revision_rows.append((path, digest))
        except (OSError, KeyError, TypeError, ValueError):
            return unavailable("source_unavailable")
    for source, stamp in stamps:
        try:
            stat = source.stat()
            if (stat.st_size, stat.st_mtime_ns) != stamp:
                return unavailable("source_unavailable")
        except OSError:
            return unavailable("source_unavailable")
    relationships = []
    evidence = []
    ids: dict[tuple[str, int, int, str], str] = {}
    def reference(loc: tuple[str, int, int, str]) -> str:
        if loc not in ids:
            ids[loc] = f"SQL{len(ids) + 1}"
            evidence.append({"id": ids[loc], "source": sources[loc]})
        return ids[loc]
    for source, target, loc in sorted(set(keys)):
        left, right = tables.get(source, set()), tables.get(target, set())
        if len(left) != 1 or len(right) != 1:
            continue
        left_loc, right_loc = next(iter(left)), next(iter(right))
        if len({left_loc[0], right_loc[0], loc[0]}) == 1:
            continue
        relationships.append({"source_entity": source, "target_entity": target,
                              "relationship_kind": "sql_foreign_key",
                              "statement": f"Declared SQL foreign key from {source} to {target}.",
                              "evidence_ids": list(dict.fromkeys(map(reference, (loc, left_loc, right_loc)))),
                              "source_candidate": True})
    for source, target, loc in sorted(set(view_refs)):
        left = views.get(source, set())
        right = tables.get(target, set()) | views.get(target, set())
        if len(left) != 1 or tables.get(source) or len(right) != 1:
            continue
        left_loc, right_loc = next(iter(left)), next(iter(right))
        if left_loc[0] == right_loc[0]:
            continue
        relationships.append({"source_entity": source, "target_entity": target,
                              "relationship_kind": "sql_view_reference",
                              "statement": f"SQL view {source} references {target} in FROM or JOIN.",
                              "evidence_ids": list(dict.fromkeys(map(reference, (loc, left_loc, right_loc)))),
                              "source_candidate": True})
    revision = hashlib.sha256(json.dumps(["sql-graph-v3", revision_rows], separators=(",", ":")).encode()).hexdigest()
    return {"status": "available", "revision": revision, "scanned_files": len(rows),
            "relationships": relationships, "evidence": evidence}
