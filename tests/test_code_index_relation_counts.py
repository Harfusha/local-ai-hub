import sqlite3
from contextlib import closing

from local_ai_hub.code_index_compact_graph import CompactCodeGraph


def test_global_counts_cover_shared_payloads_without_reading_blobs():
    with closing(sqlite3.connect(":memory:")) as db:
        graph = CompactCodeGraph(db)
        graph.initialize()
        assert graph.counts() == (0, 0)
        refs = [("one", 1, "read"), ("two", 2, "read")]
        edges = [("a", "b", "calls", "a", "b", 1)]
        for root, path in (("x", "a.py"), ("x", "b.py"), ("y", "a.py")):
            graph.put_file(root, path, "shared", "v1", "py", refs, edges)
        graph.put_file("z", "z.py", "other", "v1", "py", refs, [])
        assert graph.counts("x") == (4, 2)
        assert graph.counts("missing") == (0, 0)
        graph.remove_file("z", "z.py")
        statements = []
        db.set_trace_callback(statements.append)
        assert graph.counts() == (6, 3)
        db.set_trace_callback(None)
        plan = list(db.execute("EXPLAIN QUERY PLAN " + statements[-1]))
        assert any("COVERING INDEX compact_graph_content_counts" in row[3] for row in plan), plan
        assert any("COVERING INDEX compact_graph_file_content" in row[3] for row in plan), plan
