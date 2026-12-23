"""Build a compact graph candidate from a read-only index snapshot.

The output is a new, offline candidate. It is never installed or substituted
for the source. Runtime support must be deployed with the candidate format.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import pathlib
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing

from local_ai_hub.code_index_compact_graph import CompactCodeGraph


def _bounded_connection(path: pathlib.Path, cap: int) -> sqlite3.Connection:
    con = sqlite3.connect(path.as_uri() + "?mode=rwc", uri=True)
    page_size = int(con.execute("PRAGMA page_size").fetchone()[0])
    con.execute(f"PRAGMA max_page_count={cap // page_size}")
    con.execute("PRAGMA cache_size=-8192")
    con.execute("PRAGMA journal_mode=OFF")
    return con


def build_candidate(source: pathlib.Path, output: pathlib.Path, *, index_cap: int, graph_cap: int) -> dict[str, int]:
    if not 4096 <= index_cap <= 512 * 1024**2 or not 4096 <= graph_cap <= 512 * 1024**2:
        raise ValueError("invalid storage limits")
    source = source.resolve(strict=True)
    output = output.resolve()
    if source == output or output.exists() or not output.parent.is_dir():
        raise ValueError("output must be a new path in an existing directory")
    if shutil.disk_usage(output.parent).free < index_cap + graph_cap:
        raise OSError("insufficient free space for bounded candidate and graph")
    with tempfile.TemporaryDirectory(prefix="hub-graph-candidate-", dir=output.parent) as temp:
        folder = pathlib.Path(temp)
        candidate, graph_path = folder / "candidate.sqlite3", folder / "graph.sqlite3"
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)) as original:
            pages = int(original.execute("PRAGMA page_count").fetchone()[0])
            page_size = int(original.execute("PRAGMA page_size").fetchone()[0])
            if pages * page_size > index_cap:
                raise ValueError("source exceeds index cap")
            with closing(_bounded_connection(candidate, index_cap)) as target:
                deadline = time.monotonic() + 300

                def progress(_status: int, _remaining: int, _total: int) -> None:
                    if time.monotonic() > deadline:
                        raise TimeoutError("index snapshot exceeded 300 seconds")

                original.backup(target, pages=256, progress=progress, sleep=0.05)
        counts = collections.Counter(files=0, refs=0, edges=0)
        with closing(_bounded_connection(candidate, index_cap)) as target, \
                closing(_bounded_connection(graph_path, graph_cap)) as scratch:
            if target.execute("SELECT 1 FROM sqlite_master WHERE name='compact_graph_contents'").fetchone():
                raise ValueError("source already uses compact graph")
            graph = CompactCodeGraph(scratch)
            graph.initialize()
            scratch.execute("BEGIN")
            for root, path, digest, version, language in target.execute(
                "SELECT root,path,content_hash,analyzer_version,language FROM files ORDER BY root,path"
            ):
                refs = target.execute("SELECT name,line,kind FROM refs WHERE root=? AND path=?", (root, path)).fetchall()
                edges = target.execute(
                    "SELECT src,dst,src_name,dst_name,kind,line FROM edges WHERE root=? AND path=?", (root, path),
                ).fetchall()
                graph.put_file(root, path, digest, version, language, refs, edges)
                if graph.file_relations(root, path) != (sorted(refs), sorted(edges)):
                    raise ValueError("candidate relation verification failed")
                counts.update(files=1, refs=len(refs), edges=len(edges))
            scratch.commit()
            # Only the disposable snapshot is modified. Original rows were
            # verified above before removing the snapshot's expanded tables.
            target.execute("ATTACH DATABASE ? AS graph_source", (graph_path.as_uri() + "?mode=ro",))
            target.execute("BEGIN")
            target.execute("DROP TABLE refs")
            target.execute("DROP TABLE edges")
            compact = CompactCodeGraph(target)
            compact.initialize()
            for table in ("compact_graph_contents", "compact_graph_files", "compact_graph_terms"):
                target.execute(f"INSERT INTO {table} SELECT * FROM graph_source.{table}")
            compact.install_read_views(temporary=False)
            target.execute("CREATE VIEW refs AS SELECT * FROM compact_graph_refs")
            target.execute("CREATE VIEW edges AS SELECT * FROM compact_graph_edges")
            target.commit()
            target.execute("DETACH DATABASE graph_source")
            totals = target.execute(
                "SELECT SUM(json_array_length(compact_graph_json(c.payload,c.digest),'$[0]')),"
                "SUM(json_array_length(compact_graph_json(c.payload,c.digest),'$[1]')) "
                "FROM compact_graph_files f JOIN compact_graph_contents c ON c.id=f.content_id"
            ).fetchone()
            if tuple(int(x or 0) for x in totals) != (counts["refs"], counts["edges"]):
                raise ValueError("candidate relation counts changed")
            if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("candidate SQLite integrity check failed")
            counts["contents"] = int(target.execute("SELECT COUNT(*) FROM compact_graph_contents").fetchone()[0])
            counts["reusable_bytes"] = int(target.execute("PRAGMA freelist_count").fetchone()[0]) * int(
                target.execute("PRAGMA page_size").fetchone()[0]
            )
        counts["candidate_bytes"] = candidate.stat().st_size
        if counts["candidate_bytes"] > index_cap:
            raise ValueError("candidate exceeds index cap")
        # A hard link publishes atomically without replacing an existing path.
        os.link(candidate, output)
        return dict(counts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=pathlib.Path, required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--index-mib", type=int, default=512)
    parser.add_argument("--graph-mib", type=int, default=128)
    args = parser.parse_args()
    print(json.dumps(build_candidate(args.source, args.output, index_cap=args.index_mib * 1024**2,
                                     graph_cap=args.graph_mib * 1024**2), sort_keys=True))


if __name__ == "__main__":
    main()
