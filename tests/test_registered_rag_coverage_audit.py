import sqlite3
from contextlib import closing

from tools.audit_preprocess_inventory import rag_coverage


def test_registered_coverage_distinguishes_empty_and_unknown(tmp_path):
    projects, rag = tmp_path / "projects.sqlite", tmp_path / "rag.sqlite"
    with closing(sqlite3.connect(projects)) as con:
        con.execute("""CREATE TABLE projects(root,workspace,status,phase,paused DEFAULT 0,last_error,
                    retry_after DEFAULT 0,inventory_request_generation DEFAULT 0,inventory_completed_generation DEFAULT 0)""")
        con.executemany("INSERT INTO projects(root,workspace,status,phase) VALUES(?,?,?,?)", [
            ("a", "ws-a", "complete", "complete"), ("b", "ws-b", "queued", "rag"),
            ("c", None, "paused", "inventory"),
        ])
        con.execute("UPDATE projects SET paused=1,last_error='private detail',inventory_request_generation=2 WHERE root='c'")
        con.commit()
    with closing(sqlite3.connect(rag)) as con:
        con.execute("CREATE TABLE chunks(workspace, text)")
        con.execute("CREATE INDEX workspace_index ON chunks(workspace)")
        con.execute("INSERT INTO chunks VALUES('ws-a','private content')")
        con.commit()
    before = projects.read_bytes(), rag.read_bytes()
    rows = rag_coverage(projects, rag)
    assert [row["rag_chunks_present"] for row in rows] == [True, False, None]
    assert rows[2]["paused"] and rows[2]["has_error_detail"] and rows[2]["inventory_pending"]
    assert "private content" not in str(rows)
    assert "private detail" not in str(rows)
    assert before == (projects.read_bytes(), rag.read_bytes())


def test_reference_coverage_respects_root_and_distinguishes_sync(tmp_path):
    projects, rag = tmp_path / "projects.sqlite", tmp_path / "rag.sqlite"
    with closing(sqlite3.connect(projects)) as con:
        con.executescript("""
            CREATE TABLE projects(root,workspace,status,phase,paused DEFAULT 0,last_error,
                retry_after DEFAULT 0,inventory_request_generation DEFAULT 0,inventory_completed_generation DEFAULT 0);
            CREATE TABLE file_refs(root,path,content_hash,needs_hash,rag_hash);
            INSERT INTO projects(root,workspace,status,phase) VALUES('a','shared','complete','complete');
            INSERT INTO file_refs VALUES('a','one','h1',0,'h1'),('a','package.json','h2',0,'h2'),
                ('a','service.py','h4',0,'h4'),('a','three','h3',0,NULL);
        """)
        con.commit()
    with closing(sqlite3.connect(rag)) as con:
        con.executescript("""
            CREATE TABLE project_file_owners(workspace,root,path);
            CREATE TABLE chunks(workspace,path,text,embedding,embedding_space);
            INSERT INTO project_file_owners VALUES('shared','a','one'),('shared','other','package.json');
            INSERT INTO chunks VALUES('shared','one','private','[1,2]','space-a'),
                ('shared','package.json','private','[]','');
        """)
        con.commit()
    row = rag_coverage(projects, rag)[0]
    assert row["reference_coverage_complete"]
    assert (row["registered_references"], row["synced_references"],
            row["owned_chunked_references"], row["synced_without_owned_chunks"]) == (4, 3, 1, 2)
    classified = rag_coverage(projects, rag, classify_declarative=True, vector_metadata=True)[0]
    assert classified["semantic_expected_without_chunks"] == 1
    assert classified["declarative_without_chunks"] == 1
    assert classified["vector_metadata_complete_references"] == 1
    assert classified["semantic_expected_without_vector_metadata"] == 1
    assert "private" not in str(row)
    assert rag_coverage(projects, rag, seconds=0)[0]["reference_coverage_complete"] is False

    # A SQLite value is not necessarily a usable space label. A binary
    # vector can start with NUL and must not be interpreted as text.
    for vector, label, expected in (
        (b"\x00\x00\x80?", "space-a", 1),
        (b"", "space-a", 0),
        (b"\x01", "space-a", 0),
        (42, "space-a", 0),
        ("[1,2]", b"space-a", 0),
        ("[1,2]", " \t", 0),
        ("[1,2]", "space-a\x00other", 0),
        ("[1,2]", " space-a ", 0),
        ("[ ]", "space-a", 0),
    ):
        with closing(sqlite3.connect(rag)) as con, con:
            con.execute("UPDATE chunks SET embedding=?,embedding_space=? WHERE path='one'", (vector, label))
        checked = rag_coverage(projects, rag, vector_metadata=True)[0]
        assert checked["vector_metadata_complete_references"] == expected, (vector, label)
        assert "space-a" not in str(checked)
