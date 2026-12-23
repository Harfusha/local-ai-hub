import sqlite3
from contextlib import closing

import pytest

from local_ai_hub.code_index_compact_graph import CompactCodeGraph
from tools.migrate_compact_code_graph import build_candidate


def _source(path):
    with closing(sqlite3.connect(path)) as con, con:
        con.executescript("""
            CREATE TABLE files(root,path,content_hash,analyzer_version,language);
            CREATE TABLE refs(root,path,name,line,kind);
            CREATE TABLE edges(root,path,src,dst,src_name,dst_name,kind,line);
            CREATE TABLE symbols(name);
            INSERT INTO files VALUES('r','a','hash','v1','python'),('s','b','hash','v1','python');
            INSERT INTO refs VALUES('r','a','call',2,'call'),('s','b','call',2,'call');
            INSERT INTO edges VALUES('r','a','src','dst','src','dst','calls',2),
                                    ('s','b','src','dst','src','dst','calls',2);
            INSERT INTO symbols VALUES('kept');
        """)


def test_candidate_preserves_relations_and_original(tmp_path):
    source, output = tmp_path / "original.sqlite3", tmp_path / "candidate.sqlite3"
    _source(source)
    original = source.read_bytes()
    result = build_candidate(source, output, index_cap=1024**2, graph_cap=1024**2)
    assert (result["files"], result["contents"], result["refs"], result["edges"]) == (2, 1, 2, 2)
    assert source.read_bytes() == original
    with closing(sqlite3.connect(output)) as con:
        CompactCodeGraph(con).register_functions()
        assert con.execute("SELECT * FROM refs ORDER BY root").fetchall() == [
            ("r", "a", "call", 2, "call"), ("s", "b", "call", 2, "call"),
        ]
        assert con.execute("SELECT src,dst,kind,line FROM edges WHERE root='r'").fetchall() == [
            ("src", "dst", "calls", 2),
        ]
        assert con.execute("SELECT * FROM symbols").fetchall() == [("kept",)]
        assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    with pytest.raises(ValueError, match="new path"):
        build_candidate(source, output, index_cap=1024**2, graph_cap=1024**2)
    with pytest.raises(ValueError, match="new path"):
        build_candidate(source, source, index_cap=1024**2, graph_cap=1024**2)


def test_conflicting_content_never_publishes_candidate(tmp_path):
    source, output = tmp_path / "original.sqlite3", tmp_path / "candidate.sqlite3"
    _source(source)
    with closing(sqlite3.connect(source)) as con, con:
        con.execute("UPDATE refs SET name='different' WHERE root='s'")
    with pytest.raises(ValueError, match="conflicting"):
        build_candidate(source, output, index_cap=1024**2, graph_cap=1024**2)
    assert not output.exists()
