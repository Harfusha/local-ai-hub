from contextlib import closing
import hashlib
import sqlite3
import time

from local_ai_hub.business_logic_sql_graph import project_sql_graph
from local_ai_hub.business_logic_export import iter_business_logic_report
from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.preprocess_card_store import path_file_card_key
from local_ai_hub.repo_knowledge import query_repository_knowledge


def graph_store(tmp_path, sources):
    root = tmp_path / "project"
    root.mkdir()
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE projects(root TEXT PRIMARY KEY);
        CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT);
        CREATE TABLE content_cards(card_key TEXT,model TEXT,card_json TEXT);
        CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT);
    """)
    con.execute("INSERT INTO projects VALUES(?)", (str(root),))
    for path, content in sources.items():
        file = root / path
        file.write_text(content, encoding="utf-8")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        key = path_file_card_key(digest, "deterministic", str(root), path)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path, digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "deterministic", "{}"))
    return root, con


def test_sql_graph_rejects_rewrite_after_parsing_with_restored_mtime(tmp_path, monkeypatch):
    import os
    from local_ai_hub import business_logic_sql_graph as graph

    root, con = graph_store(tmp_path, {
        "customers.sql": "CREATE TABLE customers (id INTEGER PRIMARY KEY);",
        "orders.sql": "CREATE TABLE orders (customer_id INTEGER REFERENCES customers(id));",
    })
    original = graph.sql_view_evidence
    changed = []

    def rewrite_after_read(path, digest):
        views = original(path, digest)
        if path.name == "orders.sql":
            source = root / "customers.sql"
            before = source.stat()
            source.write_bytes(source.read_bytes().replace(b"customers", b"suppliers"))
            os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
            changed.append(source.name)
        return views

    with closing(con):
        assert len(project_sql_graph(con, str(root), deadline=time.monotonic() + 5)["relationships"]) == 1
        monkeypatch.setattr(graph, "sql_view_evidence", rewrite_after_read)
        result = project_sql_graph(con, str(root), deadline=time.monotonic() + 5)
        assert changed == ["customers.sql"]
        assert result["status"] == "source_unavailable"
        assert not result["relationships"] and not result["evidence"]


def test_sql_graph_resolves_cited_links_and_pages(tmp_path):
    root, con = graph_store(tmp_path, {
        "customers.sql": "CREATE TABLE customers (id INTEGER PRIMARY KEY);",
        "orders.sql": "CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id));",
        "invoices.sql": "CREATE TABLE invoices (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id));",
    })
    with closing(con):
        class Preprocessor:
            def project_business_logic_sql_graph(self, requested_root):
                return project_sql_graph(con, requested_root, deadline=time.monotonic() + 5)

        def query(text):
            overview = query_repository_knowledge({}, {"root": str(root), "query": text})
            assert overview["query_mode"] == "business_logic_overview"
            return attach_project_business_logic_draft(
                str(root), text, overview, Preprocessor(), limit=1,
            )["business_logic_draft"]

        first = query("business logic sql graph")
        assert query("SQL graf obchodní logiky")["claim_page"] == first["claim_page"]
        assert query("SQL graf obchodni logiky")["claim_page"] == first["claim_page"]
        assert first["sql_graph"]["scanned_files"] == 3
        assert first["claim_page"]["total"] == 2
        assert len(first["relationships"]) == 1
        assert len(first["evidence"]) == 3
        assert all(e["source"]["content_digest"] and e["source"]["quote"] for e in first["evidence"])
        second = query(first["next_query"])
        assert second["relationships"][0]["source_entity"] != first["relationships"][0]["source_entity"]
        assert "next_query" not in second
        stale = query("business logic sql graph page 1 " + "a" * 64)
        assert stale["status"] == "catalog_changed"
        (root / "customers.sql").write_text("-- changed", encoding="utf-8")
        assert query("business logic sql graph")["status"] == "source_unavailable"


def test_sql_graph_rejects_ambiguous_names_and_expired_budget(tmp_path):
    root, con = graph_store(tmp_path, {
        "a.sql": "CREATE TABLE customers (id INTEGER PRIMARY KEY);",
        "b.sql": "CREATE TABLE customers (id INTEGER PRIMARY KEY);",
        "orders.sql": "CREATE TABLE orders (customer_id INTEGER REFERENCES customers(id));",
    })
    with closing(con):
        graph = project_sql_graph(con, str(root), deadline=time.monotonic() + 5)
        assert graph["status"] == "available" and graph["relationships"] == []
        assert project_sql_graph(con, str(root), deadline=time.monotonic() - 1)["status"] == "scan_limit"
        assert project_sql_graph(con, str(root / "missing"), deadline=time.monotonic() + 5)["status"] == "project_unavailable"


def test_sql_graph_includes_constraints_declared_in_a_separate_migration(tmp_path):
    root, con = graph_store(tmp_path, {
        "schema.sql": "CREATE TABLE customers (id INTEGER PRIMARY KEY);\nCREATE TABLE orders (customer_id INTEGER);",
        "migration.sql": "ALTER TABLE orders ADD FOREIGN KEY (customer_id) REFERENCES customers(id);",
    })
    with closing(con):
        graph = project_sql_graph(con, str(root), deadline=time.monotonic() + 5)
        assert graph["status"] == "available"
        assert len(graph["relationships"]) == 1
        assert {item["source"]["path"] for item in graph["evidence"]} == {"schema.sql", "migration.sql"}


def test_sql_view_references_are_resolved_and_cited(tmp_path):
    root, con = graph_store(tmp_path, {
        "tables.sql": "CREATE TABLE customers (id INTEGER);\nCREATE TABLE orders (id INTEGER);",
        "views.sql": ("CREATE OR REPLACE VIEW sales AS SELECT c.id FROM customers c "
                      "JOIN orders o ON o.id = c.id;"),
        "summary.sql": "CREATE VIEW totals AS SELECT id FROM sales;",
    })
    with closing(con):
        graph = project_sql_graph(con, str(root), deadline=time.monotonic() + 5)
        assert graph["status"] == "available"
        assert {(r["source_entity"], r["target_entity"]) for r in graph["relationships"]} == {
            ("sales", "customers"), ("sales", "orders"), ("totals", "sales")}
        assert all(r["relationship_kind"] == "sql_view_reference" and len(r["evidence_ids"]) == 3
                   for r in graph["relationships"])
        class Preprocessor:
            def project_business_logic_sql_graph(self, requested_root):
                return project_sql_graph(con, requested_root, deadline=time.monotonic() + 5)

        query = "business logic sql graph"
        overview = query_repository_knowledge({}, {"root": str(root), "query": query})
        draft = attach_project_business_logic_draft(str(root), query, overview, Preprocessor(), limit=1)["business_logic_draft"]
        assert draft["claim_page"]["total"] == 3
        assert "references" in draft["relationships"][0]["statement"]
        assert len(draft["evidence"]) == 3
        report = "".join(iter_business_logic_report(con, str(root)))
        section = report.split("## Cross-file SQL view references", 1)[1]
        assert "sales → customers" in section and "views.sql:L1" in section and "tables.sql:L1" in section
        (root / "tables.sql").write_text("-- changed", encoding="utf-8")
        assert project_sql_graph(con, str(root), deadline=time.monotonic() + 5)["status"] == "source_unavailable"


def test_sql_views_skip_ambiguous_and_complex_references(tmp_path):
    root, con = graph_store(tmp_path, {
        "a.sql": "CREATE TABLE customers (id INTEGER);",
        "b.sql": "CREATE TABLE customers (id INTEGER);",
        "views.sql": ("CREATE VIEW ambiguous AS SELECT id FROM customers;\n"
                      "CREATE VIEW nested AS SELECT id FROM (SELECT id FROM customers) x;\n"
                      "CREATE VIEW cte AS WITH c AS (SELECT id FROM customers) SELECT id FROM c;\n"
                      "CREATE VIEW comparison AS SELECT 1 WHERE x IS DISTINCT FROM customers;\n"
                      "CREATE VIEW funcs AS SELECT 'FROM customers' FROM generate_series(1, 2);"),
    })
    with closing(con):
        graph = project_sql_graph(con, str(root), deadline=time.monotonic() + 5)
        assert graph["status"] == "available" and graph["relationships"] == []


def test_sql_views_preserve_qualified_and_quoted_names(tmp_path):
    root, con = graph_store(tmp_path, {
        "tables.sql": 'CREATE TABLE sales."Order" (id INTEGER);',
        "view.sql": 'CREATE VIEW sales.summary AS SELECT id FROM sales."Order";',
        "other.sql": 'CREATE VIEW other AS SELECT id FROM sales."order";',
    })
    with closing(con):
        graph = project_sql_graph(con, str(root), deadline=time.monotonic() + 5)
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            ("sales.summary", 'sales."Order"')]


def test_sql_views_resolve_ctes_subqueries_and_set_branches(tmp_path):
    root, con = graph_store(tmp_path, {
        "tables.sql": ("CREATE TABLE customers (id INTEGER);\nCREATE TABLE orders (id INTEGER);\n"
                       "CREATE TABLE c (id INTEGER);"),
        "views.sql": ("CREATE VIEW sales AS WITH RECURSIVE c(id) AS (SELECT id FROM customers), "
                      "d AS (SELECT id FROM c JOIN orders ON c.id = orders.id) "
                      "SELECT id FROM (SELECT id FROM d) nested UNION ALL SELECT id FROM customers;\n"
                      "CREATE VIEW subquery AS SELECT (SELECT id FROM orders) AS id FROM customers;"),
    })
    with closing(con):
        graph = project_sql_graph(con, str(root), deadline=time.monotonic() + 5)
        assert graph["status"] == "available"
        pairs = {(r["source_entity"], r["target_entity"]) for r in graph["relationships"]}
        assert pairs == {("sales", "customers"), ("sales", "orders"),
                         ("subquery", "orders"), ("subquery", "customers")}
        assert all(r["target_entity"] != "c" for r in graph["relationships"])


def test_nested_ctes_are_not_confused_with_tables(tmp_path):
    root, con = graph_store(tmp_path, {
        "tables.sql": "CREATE TABLE c (id INTEGER); CREATE TABLE real_table (id INTEGER);",
        "views.sql": "CREATE VIEW v AS SELECT id FROM (WITH c AS (SELECT id FROM real_table) SELECT id FROM c) q;",
    })
    with closing(con):
        graph = project_sql_graph(con, str(root), deadline=time.monotonic() + 5)
        assert graph["status"] == "available" and graph["relationships"] == []


def test_materialized_view_with_column_list_and_no_data(tmp_path):
    root, con = graph_store(tmp_path, {
        "table.sql": "CREATE TABLE orders (id INTEGER);",
        "view.sql": "CREATE MATERIALIZED VIEW sales(order_id) AS SELECT id FROM orders WITH NO DATA;",
    })
    with closing(con):
        graph = project_sql_graph(con, str(root), deadline=time.monotonic() + 5)
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [("sales", "orders")]
