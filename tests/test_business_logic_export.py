from contextlib import closing
import hashlib
import json
import sqlite3

import pytest

from local_ai_hub.business_logic_export import _render_draft, _section_anchor, iter_business_logic_report, main
from local_ai_hub.preprocess_card_store import path_file_card_key
from local_ai_hub.preprocess_cards import (
    _business_logic_page_digest, _project_business_logic_evidence, _validated_project_business_logic,
)


def _index(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b"def ship(order):\n    if not order.paid:\n        raise ValueError()\n"
    (root / "orders.py").write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    model = "deterministic"
    row = {"path": "orders.py", "content_hash": digest, "model": model,
           "card_key": path_file_card_key(digest, model, str(root), "orders.py"), "card_json": "{}"}
    db = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""
            CREATE TABLE projects(root TEXT PRIMARY KEY);
            CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT);
            CREATE TABLE content_cards(card_key TEXT,card_json TEXT,model TEXT);
            CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT);
        """)
        con.execute("INSERT INTO projects VALUES(?)", (str(root),))
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), row["path"], digest, row["card_key"]))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (row["card_key"], "{}", model))
        inventory = _project_business_logic_evidence(str(root), [row], total_files=1, max_evidence=64, per_file_limit=64)
        evidence = inventory["evidence"]
        assert evidence
        draft = _validated_project_business_logic({
            "summary": "", "rules": [{"statement": "Order must be paid.",
                                      "evidence_ids": [evidence[0]["id"]]}],
            "processes": [], "entities": [], "relationships": [],
        }, inventory)
        assert draft["status"] == "generated_draft"
        con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,?)",
                    (str(root), row["path"], _business_logic_page_digest(inventory), json.dumps(draft)))
        con.commit()
    return root, db


def test_export_reads_current_cited_drafts_and_rejects_stale_sources(tmp_path, capsys):
    root, db = _index(tmp_path)
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    report = capsys.readouterr().out
    assert "Order must be paid." in report
    assert "orders.py:L" in report
    assert "Files with current cached synthesis: 1" in report
    (root / "orders.py").write_text("def ship(order):\n    return order\n", encoding="utf-8")
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    report = capsys.readouterr().out
    assert "Order must be paid." not in report
    assert "Files with current cached synthesis: 0" in report


def test_export_source_fallback_and_unknown_project(tmp_path, capsys):
    root, db = _index(tmp_path)
    with closing(sqlite3.connect(db)) as con:
        con.row_factory = sqlite3.Row
        con.execute("DELETE FROM project_business_logic_pages")
        report = "".join(iter_business_logic_report(con, str(root)))
        assert "Source observation" in report
        assert "Files with current cached synthesis: 0" in report
        with pytest.raises(ValueError, match="not registered"):
            list(iter_business_logic_report(con, "unknown"))
    assert main(["--root", str(tmp_path), "--index-db", str(db)]) == 1
    assert "not registered" in capsys.readouterr().err


def test_export_source_appendix_includes_observations_beyond_draft_window(tmp_path, capsys):
    root, db = _index(tmp_path)
    source = root / "orders.py"
    source.write_text("\n".join(
        f"def rule_{i}(amount):\n    if amount < {i}:\n        return False\n    return True\n"
        for i in range(90)
    ) + "\ndef fulfill(order, payment):\n    order.validate()\n    payment.capture()\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    key = path_file_card_key(digest, "deterministic", str(root), "orders.py")
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE file_refs SET content_hash=?,card_key=?", (digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "{}", "deterministic"))
        con.execute("DELETE FROM project_business_logic_pages")
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    report = capsys.readouterr().out
    appendix = report.split("## Supported source observations", 1)[1]
    assert r"rule\_0" in appendix and r"rule\_89" in appendix
    assert "Source observation" in appendix and "orders.py:L" in appendix
    assert "Observed flow" in appendix and "validate()" in appendix and "capture()" in appendix
    source.write_text("# changed\n", encoding="utf-8")
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    assert "## Supported source observations" not in capsys.readouterr().out


def test_export_source_appendix_includes_sql_tables_and_relationships(tmp_path, capsys):
    root, db = _index(tmp_path)
    source = root / "schema.sql"
    source.write_text("CREATE TABLE customers (id INTEGER PRIMARY KEY);\n" + "\n".join(
        f"CREATE TABLE order_{i} (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id));"
        for i in range(75)
    ), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    key = path_file_card_key(digest, "deterministic", str(root), "schema.sql")
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE file_refs SET path=?,content_hash=?,card_key=?", ("schema.sql", digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "{}", "deterministic"))
        con.execute("DELETE FROM project_business_logic_pages")
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    appendix = capsys.readouterr().out.split("## Supported source observations", 1)[1]
    assert "**Entities**" in appendix and "**Relationships**" in appendix
    assert r"order\_74" in appendix and "customers" in appendix


@pytest.mark.parametrize("state", ["unique", "duplicate", "stale"])
def test_export_resolves_only_unique_cross_file_sql_foreign_keys(tmp_path, capsys, state):
    root, db = _index(tmp_path)
    sources = {
        "customers.sql": "CREATE TABLE customers (id INTEGER PRIMARY KEY);",
        "orders.sql": "CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id));",
    }
    if state == "duplicate":
        sources["other.sql"] = "CREATE TABLE customers (id INTEGER PRIMARY KEY);"
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("DELETE FROM file_refs")
        con.execute("DELETE FROM project_business_logic_pages")
        for path, content in sources.items():
            (root / path).write_text(content, encoding="utf-8")
            digest = hashlib.sha256((root / path).read_bytes()).hexdigest()
            key = path_file_card_key(digest, "deterministic", str(root), path)
            con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path, digest, key))
            con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "{}", "deterministic"))
    if state == "stale":
        (root / "customers.sql").write_text("-- changed", encoding="utf-8")
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    report = capsys.readouterr().out
    if state != "unique":
        assert "## Cross-file SQL relationships" not in report
    else:
        graph = report.split("## Cross-file SQL relationships", 1)[1]
        assert "orders → customers" in graph
        assert "orders.sql:L1-L1" in graph and "customers.sql:L1-L1" in graph


def test_render_drops_uncited_claims_and_escapes_markdown():
    draft = {"evidence": [{"id": "E1", "source": {"path": "a[1].py", "start_line": 2, "end_line": 3}}],
             "rules": [{"statement": "Safe *rule*\n# heading", "evidence_ids": ["E1"]},
                       {"statement": "Unsupported", "evidence_ids": ["missing"]}]}
    report = "".join(_render_draft("a[1].py", draft))
    assert r"a\[1\].py" in report
    assert r"Safe \*rule\* \# heading" in report
    assert "Unsupported" not in report


def test_export_cross_file_sql_includes_separate_constraint_migrations():
    from local_ai_hub.business_logic_export import _render_cross_file_sql

    tables = {"orders": {("schema.sql", 2, 2)}, "customers": {("schema.sql", 1, 1)}}
    keys = {("orders", "customers", "migration.sql", 1, 1)}
    report = "".join(_render_cross_file_sql(tables, keys))
    assert "orders → customers" in report
    assert "migration.sql:L1-L1" in report


def test_render_includes_cited_observed_flow_once():
    draft = {
        "evidence": [{"id": "E1", "source": {"path": "orders.py", "start_line": 1, "end_line": 5},
                      "flow": {"steps": [{"id": "check", "title": "Check payment"},
                                         {"id": "ship", "title": "Ship order"}],
                               "transitions": [{"from": "check", "to": "ship", "condition": "paid"},
                                               {"from": [], "to": "ship"}]}}],
        "processes": [{"title": "Shipping", "statement": "Check then ship", "evidence_ids": ["E1"]},
                      {"title": "Dispatch", "statement": "Ship order", "evidence_ids": ["E1"]}],
    }
    report = "".join(_render_draft("orders.py", draft))
    assert report.count("Observed flow") == 1
    assert "check → ship — paid" in report


def test_export_publishes_utf8_without_overwriting(tmp_path, capsys):
    root, db = _index(tmp_path)
    output = tmp_path / "report.md"
    args = ["--root", str(root), "--index-db", str(db), "--output", str(output)]
    assert main(args) == 0
    content = output.read_bytes()
    assert b"Order must be paid." in content
    assert main(args) == 1
    assert output.read_bytes() == content
    assert "export failed" in capsys.readouterr().err
    assert sorted(p.name for p in tmp_path.iterdir()) == ["index.sqlite", "project", "report.md"]


def test_export_indexes_only_rendered_cited_sections(tmp_path, capsys):
    root, db = _index(tmp_path)
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    report = capsys.readouterr().out
    anchor = _section_anchor("orders.py", "Rules")
    assert f'<a id="{anchor}"></a>' in report
    assert f"[orders.py](#{anchor})" in report
    assert f"[orders.py](#{_section_anchor('orders.py', 'Processes')})" not in report
    assert "[project index](#business-index)" in report
    (root / "orders.py").write_text("# changed\n", encoding="utf-8")
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    assert f"[orders.py](#{anchor})" not in capsys.readouterr().out
