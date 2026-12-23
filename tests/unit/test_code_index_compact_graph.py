import sqlite3
from contextlib import closing

import pytest

from local_ai_hub.code_index_compact_graph import (
    CompactCodeGraph, EDGE_SOURCE_NAME, EDGE_TARGET, EDGE_TARGET_NAME, REF_NAME,
)
from tools.verify_compact_code_graph import verify


REFS = [("call", 4, "call"), ("call", 4, "call"), ("other", 8, "call")]
EDGES = [("A/run", "pkg/call", "run", "call", "calls", 4)]


def test_shared_content_preserves_duplicates_and_scopes_search():
    with closing(sqlite3.connect(":memory:")) as con:
        graph = CompactCodeGraph(con)
        graph.initialize()
        graph.put_file("root", "a.py", "hash", "v1", "python", REFS, EDGES)
        graph.put_file("other", "b.py", "hash", "v1", "python", reversed(REFS), EDGES)
        assert con.execute("SELECT COUNT(*) FROM compact_graph_contents").fetchone()[0] == 1
        assert graph.file_relations("root", "a.py") == (sorted(REFS), sorted(EDGES))
        assert graph.candidate_files("root", "call", REF_NAME | EDGE_TARGET_NAME) == ["a.py"]
        assert graph.candidate_files("root", "run", EDGE_SOURCE_NAME) == ["a.py"]
        assert graph.candidate_files("root", "pkg/call", EDGE_TARGET) == ["a.py"]
        assert graph.candidate_files("root", "missing", REF_NAME) == []
        graph.remove_file("root", "a.py")
        assert graph.file_relations("root", "a.py") is None
        assert graph.file_relations("other", "b.py") is not None
        graph.remove_file("other", "b.py")
        assert con.execute("SELECT COUNT(*) FROM compact_graph_contents").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM compact_graph_terms").fetchone()[0] == 0


def test_conflicting_identity_rolls_back_and_replacement_collects_old_content():
    with closing(sqlite3.connect(":memory:")) as con:
        graph = CompactCodeGraph(con)
        graph.initialize()
        graph.put_file("root", "a", "hash", "v1", "python", REFS, EDGES)
        with pytest.raises(ValueError, match="conflicting"):
            graph.put_file("root", "a", "hash", "v1", "python", [], [])
        assert graph.file_relations("root", "a") == (sorted(REFS), sorted(EDGES))
        graph.put_file("root", "a", "new", "v1", "python", [], [])
        assert con.execute("SELECT COUNT(*) FROM compact_graph_contents").fetchone()[0] == 1
        assert graph.candidate_files("root", "call", REF_NAME) == []


def test_payload_integrity_limits_and_caller_transaction():
    with closing(sqlite3.connect(":memory:")) as con:
        graph = CompactCodeGraph(con, max_payload_bytes=1000)
        graph.initialize()
        con.execute("BEGIN")
        graph.put_file("root", "a", "hash", "v1", "python", REFS, EDGES)
        con.rollback()
        assert graph.file_relations("root", "a") is None
        graph.put_file("root", "a", "hash", "v1", "python", REFS, EDGES)
        con.execute("UPDATE compact_graph_contents SET digest='invalid'")
        with pytest.raises(ValueError, match="digest"):
            graph.file_relations("root", "a")
        with pytest.raises(ValueError, match="exceeds"):
            graph.put_file("root", "b", "other", "v1", "python", [("x" * 2000, 1, "call")], [])
        with pytest.raises(ValueError, match="pagination"):
            graph.candidate_files("root", "call", REF_NAME, limit=251)


def test_read_only_verifier_round_trips_source(tmp_path):
    source = tmp_path / "source.sqlite3"
    with closing(sqlite3.connect(source)) as con, con:
        con.executescript("""
            CREATE TABLE files(root,path,content_hash,analyzer_version,language);
            CREATE TABLE refs(root,path,name,line,kind);
            CREATE TABLE edges(root,path,src,dst,src_name,dst_name,kind,line);
            INSERT INTO files VALUES('root','a.py','hash','v1','python');
        """)
        con.executemany("INSERT INTO refs VALUES('root','a.py',?,?,?)", REFS)
        con.executemany("INSERT INTO edges VALUES('root','a.py',?,?,?,?,?,?)", EDGES)
    before = source.read_bytes()
    result = verify(source, per_root=0, max_bytes=1024**2, verify_sql=True)
    assert (result["files"], result["refs"], result["edges"], result["contents"]) == (1, 3, 1, 1)
    assert source.read_bytes() == before


def test_sql_projections_preserve_duplicates_and_use_name_postings():
    with closing(sqlite3.connect(":memory:")) as con:
        graph = CompactCodeGraph(con)
        graph.initialize()
        graph.put_file("root", "a", "hash", "v1", "python", REFS, EDGES)
        graph.put_file("other", "b", "hash", "v1", "python", REFS, EDGES)
        graph.install_read_views()
        assert con.execute(
            "SELECT name,line,kind FROM compact_graph_refs WHERE root='root' AND path='a' ORDER BY name,line"
        ).fetchall() == sorted(REFS)
        assert con.execute(
            "SELECT name,line,kind FROM compact_graph_ref_names WHERE root='root' AND name='call'"
        ).fetchall() == [("call", 4, "call"), ("call", 4, "call")]
        for view, column, value in (
            ("edge_sources", "src_name", "run"), ("edge_targets", "dst_name", "call"),
            ("edge_sources_full", "src", "A/run"), ("edge_targets_full", "dst", "pkg/call"),
        ):
            assert con.execute(
                f"SELECT src,dst,src_name,dst_name,kind,line FROM compact_graph_{view} "
                f"WHERE root=? AND {column}=?", ("root", value),
            ).fetchall() == EDGES
        assert con.execute(
            "SELECT src,dst,src_name,dst_name,kind,line FROM compact_graph_edges WHERE root=? AND path=?",
            ("other", "b"),
        ).fetchall() == EDGES
