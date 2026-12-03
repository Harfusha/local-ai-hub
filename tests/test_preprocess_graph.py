"""Tests for dependency graph centrality and architectural hub detection."""

from src.local_ai_hub.preprocess_graph import (
    analyze_repo_graph,
    build_graph_from_db,
    compute_pagerank,
)


def test_compute_pagerank_simple_graph():
    # A points to B and C; B points to C; C points to A
    edges = {
        "A": ["B", "C"],
        "B": ["C"],
        "C": ["A"],
    }
    nodes = ["A", "B", "C"]
    ranks = compute_pagerank(edges, nodes)
    assert len(ranks) == 3
    # Sum of PageRanks should equal approximately 1.0
    assert abs(sum(ranks.values()) - 1.0) < 1e-4
    # C has incoming edges from both A and B, so C should have high rank
    assert ranks["C"] > ranks["B"]


def test_analyze_repo_graph_hub_detection():
    # Backbone module "core.py" is imported by many worker modules
    nodes = ["core.py", "w1.py", "w2.py", "w3.py", "w4.py", "leaf.py"]
    edges = {
        "w1.py": ["core.py"],
        "w2.py": ["core.py"],
        "w3.py": ["core.py"],
        "w4.py": ["core.py"],
        "leaf.py": ["w1.py"],
    }
    result = analyze_repo_graph(edges, nodes, hub_top_percent=0.25, min_in_degree_for_hub=2)
    assert result.is_hub("core.py") is True
    assert result.is_hub("leaf.py") is False
    assert result.get_score("core.py") > result.get_score("leaf.py")
    assert "core.py" in result.top_backbones


def test_graph_reads_only_requested_repository_and_never_uses_foreign_facts(tmp_path):
    import sqlite3
    from contextlib import closing
    database = tmp_path / "deterministic.sqlite3"
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("CREATE TABLE files(root TEXT,path TEXT)")
        con.execute("CREATE TABLE facts(root TEXT,path TEXT,kind TEXT,value TEXT)")
        con.executemany("INSERT INTO files VALUES(?,?)", [
            ("/owned", "source.py"), ("/owned", "syrup.py"),
            ("/foreign", "source.py"), ("/foreign", "secret.py"),
        ])
        con.executemany("INSERT INTO facts VALUES(?,?,?,?)", [
            ("/owned", "source.py", "import", "syrup"),
            ("/foreign", "source.py", "import", "syrup"),
            ("/foreign", "secret.py", "import", "syrup"),
        ])
    edges, files = build_graph_from_db(database, "/owned")
    assert files == ["source.py", "syrup.py"]
    assert edges == {"source.py": ["syrup.py"]}
    assert build_graph_from_db(database, "/unindexed") == ({}, [])


def test_graph_does_not_guess_ambiguous_module_stems_or_add_stale_source_rows(tmp_path):
    import sqlite3
    from contextlib import closing
    database = tmp_path / "deterministic.sqlite3"
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("CREATE TABLE files(root TEXT,path TEXT)")
        con.execute("CREATE TABLE facts(root TEXT,path TEXT,kind TEXT,value TEXT)")
        con.executemany("INSERT INTO files VALUES('/repo',?)", [(name,) for name in ("main.py", "a/core.py", "b/core.py")])
        con.executemany("INSERT INTO facts VALUES('/repo',?,'import',?)", [
            ("main.py", "core"), ("main.py", "a.core"), ("deleted.py", "b.core"),
        ])
    edges, files = build_graph_from_db(database, "/repo")
    assert edges == {"main.py": ["a/core.py"]}
    assert "deleted.py" not in files
