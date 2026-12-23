"""Verify a compact graph against a read-only code index in temporary storage."""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing

from local_ai_hub.code_index_compact_graph import (
    CompactCodeGraph, EDGE_SOURCE, EDGE_SOURCE_NAME, EDGE_TARGET, EDGE_TARGET_NAME, REF_NAME,
)


def verify(source: pathlib.Path, *, per_root: int, max_bytes: int, verify_sql: bool = False) -> dict[str, int]:
    if per_root < 0 or not 1 <= max_bytes <= 512 * 1024**2:
        raise ValueError("invalid verification limits")
    uri = source.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None, timeout=5)) as original:
        groups: dict[str, list[tuple[str, str, str, str, str]]] = collections.defaultdict(list)
        for row in original.execute(
            "SELECT root,path,content_hash,analyzer_version,language FROM files LIMIT 100001"
        ):
            groups[row[0]].append(row)
        if sum(map(len, groups.values())) > 100000:
            raise ValueError("source exceeds verification file limit")
        selected = [
            row for group in groups.values()
            for row in sorted(group, key=lambda item: hashlib.sha256(item[1].encode()).digest())[
                :per_root or None
            ]
        ]
        with tempfile.TemporaryDirectory(prefix="hub-compact-graph-") as directory:
            if shutil.disk_usage(directory).free < max_bytes:
                raise OSError("insufficient free space for bounded scratch database")
            scratch = pathlib.Path(directory) / "graph.sqlite3"
            with closing(sqlite3.connect(scratch)) as target:
                page_size = int(target.execute("PRAGMA page_size").fetchone()[0])
                target.execute(f"PRAGMA max_page_count={max(1, max_bytes // page_size)}")
                target.execute("PRAGMA cache_size=-8192")
                target.execute("PRAGMA journal_mode=OFF")
                graph = CompactCodeGraph(target)
                graph.initialize()
                if verify_sql:
                    graph.install_read_views()
                counts = collections.Counter(files=0, changed=0, refs=0, edges=0)
                probes: dict[tuple[str, int], str] = {}
                expected: dict[tuple[str, int], list[str]] = collections.defaultdict(list)
                projected_roots: set[str] = set()
                for root, path, content_hash, version, language in selected:
                    original.execute("BEGIN")
                    try:
                        identity = original.execute(
                            "SELECT content_hash,analyzer_version,language FROM files WHERE root=? AND path=?",
                            (root, path),
                        ).fetchone()
                        if identity != (content_hash, version, language):
                            counts["changed"] += 1
                            continue
                        refs = original.execute(
                            "SELECT name,line,kind FROM refs WHERE root=? AND path=?", (root, path)
                        ).fetchall()
                        edges = original.execute(
                            "SELECT src,dst,src_name,dst_name,kind,line FROM edges WHERE root=? AND path=?",
                            (root, path),
                        ).fetchall()
                    finally:
                        original.execute("ROLLBACK")
                    with target:
                        graph.put_file(root, path, content_hash, version, language, refs, edges)
                    restored = graph.file_relations(root, path)
                    if restored != (sorted(refs), sorted(edges)):
                        raise ValueError("compact graph relation mismatch")
                    if verify_sql and root not in projected_roots:
                        sql_refs = target.execute(
                            "SELECT name,line,kind FROM compact_graph_refs WHERE root=? AND path=?", (root, path)
                        ).fetchall()
                        sql_edges = target.execute(
                            "SELECT src,dst,src_name,dst_name,kind,line FROM compact_graph_edges "
                            "WHERE root=? AND path=?", (root, path),
                        ).fetchall()
                        if sorted(sql_refs) != sorted(refs) or sorted(sql_edges) != sorted(edges):
                            raise ValueError("compact graph SQL projection mismatch")
                        projected_roots.add(root)
                        counts["file_projection_checks"] += 1
                    terms = {
                        REF_NAME: {r[0] for r in refs},
                        EDGE_SOURCE_NAME: {e[2] for e in edges},
                        EDGE_TARGET_NAME: {e[3] for e in edges},
                        EDGE_SOURCE: {e[0] for e in edges},
                        EDGE_TARGET: {e[1] for e in edges},
                    }
                    for role, values in terms.items():
                        key = (root, role)
                        if values and key not in probes:
                            probes[key] = min(values)
                        if key in probes and probes[key] in values:
                            expected[key].append(path)
                    counts.update(files=1, refs=len(refs), edges=len(edges))
                for (root, role), term in probes.items():
                    paths: list[str] = []
                    while True:
                        page = graph.candidate_files(root, term, role, limit=250, offset=len(paths))
                        paths.extend(page)
                        if len(page) < 250:
                            break
                    if paths != sorted(expected[(root, role)]):
                        raise ValueError("compact graph search mismatch")
                    counts["search_checks"] += 1
                    if verify_sql:
                        view, column = {
                            REF_NAME: ("ref_names", "name"),
                            EDGE_SOURCE_NAME: ("edge_sources", "src_name"),
                            EDGE_TARGET_NAME: ("edge_targets", "dst_name"),
                            EDGE_SOURCE: ("edge_sources_full", "src"),
                            EDGE_TARGET: ("edge_targets_full", "dst"),
                        }[role]
                        deadline = time.perf_counter() + 5.0
                        target.set_progress_handler(lambda: int(time.perf_counter() >= deadline), 1000)
                        started = time.perf_counter()
                        try:
                            sql_paths = [r[0] for r in target.execute(
                                f"SELECT DISTINCT path FROM compact_graph_{view} "
                                f"WHERE root=? AND {column}=? ORDER BY path", (root, term),
                            )]
                        finally:
                            target.set_progress_handler(None, 0)
                        elapsed_ms = round((time.perf_counter() - started) * 1000)
                        counts["max_sql_search_ms"] = max(counts["max_sql_search_ms"], elapsed_ms)
                        if sql_paths != paths:
                            raise ValueError("compact graph SQL search mismatch")
                        counts["sql_search_checks"] += 1
                counts["roots"] = len(groups)
                counts["contents"] = int(target.execute("SELECT COUNT(*) FROM compact_graph_contents").fetchone()[0])
                counts["scratch_bytes"] = scratch.stat().st_size
                return dict(counts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=pathlib.Path, required=True)
    parser.add_argument("--per-root", type=int, default=32, help="sample per root; 0 verifies all files")
    parser.add_argument("--max-mib", type=int, default=128, help="scratch database cap, at most 512 MiB")
    parser.add_argument("--verify-sql", action="store_true", help="also verify bounded SQL projections")
    args = parser.parse_args()
    print(json.dumps(verify(args.source, per_root=args.per_root, max_bytes=args.max_mib * 1024**2,
                            verify_sql=args.verify_sql), sort_keys=True))


if __name__ == "__main__":
    main()
