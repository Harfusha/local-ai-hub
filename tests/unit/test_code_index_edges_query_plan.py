import sqlite3
import hashlib
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import pytest

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.code_index_compact_graph import CompactCodeGraph


def _index(tmp_path: Path) -> CodeIndex:
    def read_snapshot(path: Path, **_kwargs):
        content = path.read_bytes()
        return hashlib.sha256(content).hexdigest(), content.decode("utf-8").splitlines()

    return CodeIndex(
        {"server": {"state_dir": str(tmp_path / "state")}},
        SimpleNamespace(max_file_bytes=10_000_000, _read_snapshot=read_snapshot),
    )


def _record_query(monkeypatch, index: CodeIndex, call):
    original_connect = index._connect
    recorded: list[tuple[str, tuple[object, ...]]] = []

    class RecordingConnection:
        def __init__(self, connection: sqlite3.Connection):
            self.connection = connection

        def execute(self, sql: str, parameters=()):
            recorded.append((sql, tuple(parameters)))
            return self.connection.execute(sql, parameters)

        def close(self) -> None:
            self.connection.close()

        def __getattr__(self, item):
            return getattr(self.connection, item)

    monkeypatch.setattr(
        index, "_connect", lambda **kwargs: RecordingConnection(original_connect(**kwargs))
    )
    try:
        result = call()
    finally:
        monkeypatch.setattr(index, "_connect", original_connect)
    assert recorded
    return result, recorded[-1]


def _plan_uses_posting_index(index: CodeIndex, sql: str, params: tuple[object, ...]) -> None:
    with closing(index._connect()) as con:
        rows = con.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
    details = " ".join(str(row[3]) for row in rows)
    assert "SEARCH t USING PRIMARY KEY (term=?)" in details, details
    assert "compact_graph_file_content (content_id=? AND root=?)" in details, details


def _insert_edge(
    index: CodeIndex,
    root: str,
    src: str,
    dst: str,
    *,
    kind: str = "calls",
    path: str = "manual.py",
) -> None:
    src_name = src.replace("\\", "/").rsplit("/", 1)[-1].rsplit("::", 1)[-1]
    dst_name = dst.replace("\\", "/").rsplit("/", 1)[-1].rsplit("::", 1)[-1]
    with closing(index._connect()) as con:
        graph = CompactCodeGraph(con)
        refs, edges = graph.file_relations(root, path) or ([], [])
        edges.append((src, dst, src_name, dst_name, kind, 1))
        digest = hashlib.sha256(repr(edges).encode()).hexdigest()
        graph.put_file(root, path, digest, "fixture", "python", refs, edges)
        con.commit()


def test_public_caller_and_callee_queries_use_named_point_indices(tmp_path, monkeypatch):
    index = _index(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "calls.py").write_text(
        "def target():\n    pass\n\ndef caller():\n    target()\n", encoding="utf-8"
    )
    assert index.update_file(str(root), "calls.py")["success"]
    with closing(index._connect()) as con:
        graph = CompactCodeGraph(con)
        for n in range(500):
            graph.put_file(str(root), f"noise/{n}.py", f"noise-{n}", "fixture", "python", [],
                           [(f"caller_{n}", f"target_{n}", f"caller_{n}", f"target_{n}", "calls", 1)])
        con.execute("ANALYZE compact_graph_terms")
        con.commit()

    callers, caller_query = _record_query(
        monkeypatch, index, lambda: index.find_callers(str(root), "target")
    )
    callees, callee_query = _record_query(
        monkeypatch, index, lambda: index.find_callees(str(root), "caller")
    )

    assert callers["success"] and [row["caller"] for row in callers["callers"]] == ["caller"]
    assert callees["success"] and [row["callee"] for row in callees["callees"]] == ["target"]
    _plan_uses_posting_index(index, *caller_query)
    _plan_uses_posting_index(index, *callee_query)


def test_single_and_batch_ingestion_populate_endpoint_names_and_isolate_roots(tmp_path):
    index = _index(tmp_path)
    single_root = tmp_path / "single"
    batch_root = tmp_path / "batch"
    single_root.mkdir()
    batch_root.mkdir()
    (single_root / "one.py").write_text(
        "def shared_target():\n    pass\n\ndef single_caller():\n    shared_target()\n",
        encoding="utf-8",
    )
    (batch_root / "one.py").write_text(
        "def shared_target():\n    pass\n\ndef batch_caller():\n    shared_target()\n",
        encoding="utf-8",
    )

    assert index.update_file(str(single_root), "one.py")["success"]
    assert index.update_files_batch(str(batch_root), ["one.py"])["success"]
    with closing(index._connect()) as con:
        names = con.execute(
            "SELECT root, src_name, dst_name FROM edges WHERE kind='calls' ORDER BY root"
        ).fetchall()
    assert {(row[0], row[1], row[2]) for row in names} == {
        (str(single_root.resolve()), "single_caller", "shared_target"),
        (str(batch_root.resolve()), "batch_caller", "shared_target"),
    }
    assert [r["caller"] for r in index.find_callers(str(single_root), "shared_target")["callers"]] == [
        "single_caller"
    ]


def test_qualified_unqualified_and_literal_wildcard_names_keep_semantics(tmp_path):
    index = _index(tmp_path)
    root_path = tmp_path / "repo"
    root_path.mkdir()
    root = str(root_path.resolve())
    _insert_edge(index, root, "pkg::Owner::method", "target")
    _insert_edge(index, root, "other::method", "other_target")
    _insert_edge(index, root, "wildcard_caller", "wild%_card")
    _insert_edge(index, root, "wildcard_false_positive", "wildXXcard")
    _insert_edge(index, root, "not_a_call", "wild%_card", kind="reference")

    assert [r["caller"] for r in index.find_callers(root, "target")["callers"]] == [
        "pkg::Owner::method"
    ]
    assert [r["callee"] for r in index.find_callees(root, "pkg::Owner::method")["callees"]] == [
        "target"
    ]
    assert {r["callee"] for r in index.find_callees(root, "method")["callees"]} == {
        "target",
        "other_target",
    }
    assert [r["caller"] for r in index.find_callers(root, "wild%_card")["callers"]] == [
        "wildcard_caller"
    ]


def test_legacy_edges_schema_requires_offline_migration(tmp_path):
    index = _index(tmp_path)
    root = str((tmp_path / "repo").resolve())
    _insert_edge(index, root, "pkg::owner", "target")
    with closing(index._connect()) as con:
        con.execute("DROP VIEW edges")
        con.execute("CREATE TABLE edges(root,path,src,dst)")
        con.commit()
        with pytest.raises(RuntimeError, match="offline compact-graph migration"):
            index._schema(con)


def test_caller_order_and_limit_metadata_are_preserved(tmp_path):
    index = _index(tmp_path)
    root_path = tmp_path / "repo"
    root_path.mkdir()
    root = str(root_path.resolve())
    _insert_edge(index, root, "later_caller", "limited_target", path="z.py")
    _insert_edge(index, root, "first_caller", "limited_target", path="a.py")

    limited = index.find_callers(root, "limited_target", limit=1)
    next_page = index.find_callers(root, "limited_target", limit=1, offset=1)

    assert [row["caller"] for row in limited["callers"]] == ["first_caller"]
    assert limited["truncated"] is True
    assert [row["caller"] for row in next_page["callers"]] == ["later_caller"]
    assert next_page["offset"] == 1
    assert next_page["total_matches"] == 2
    assert next_page["has_more"] is False
