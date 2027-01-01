import sqlite3
from contextlib import closing

import pytest

from tools.audit_preprocess_inventory import stored_vector_witness


def _stores(tmp_path, vectors):
    projects, rag = tmp_path / "projects.db", tmp_path / "rag.db"
    with closing(sqlite3.connect(projects)) as con:
        con.execute("CREATE TABLE projects(root TEXT,workspace TEXT)")
        con.execute("INSERT INTO projects VALUES('root','workspace')")
        con.commit()
    with closing(sqlite3.connect(rag)) as con:
        con.execute("CREATE TABLE chunks(workspace TEXT,embedding_space TEXT,embedding BLOB)")
        con.executemany("INSERT INTO chunks VALUES('workspace','space',?)", ((v,) for v in vectors))
        con.commit()
    return projects, rag


def test_stored_vector_witness_counts_only_numeric_normalizable_vectors(tmp_path):
    vectors = [
        "[1,0]", "[0.0,1.0]",
        '["1","0"]', "[true,false]", "[[1],[0]]", "[0,0]",
        "[1e309,0]", "[1e-300,0]",
    ]
    projects, rag = _stores(tmp_path, vectors)
    report = stored_vector_witness(projects, rag, "root")
    assert report["status"] == "scored"
    assert report["sample_rows"] == len(vectors)
    assert report["valid_vectors"] == 2
    assert report["dimension"] == 2
    assert report["finite_scores"] is True


@pytest.mark.parametrize("query", ['["1","0"]', "[true,false]", "[[1],[0]]", "[0,0]", "[1e309,0]"])
def test_stored_vector_witness_rejects_malformed_query(tmp_path, query):
    projects, rag = _stores(tmp_path, [query, "[0,1]"])
    assert stored_vector_witness(projects, rag, "root")["status"] == "invalid_query_vector"
