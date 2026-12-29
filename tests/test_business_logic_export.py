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
            CREATE TABLE project_cards(root TEXT PRIMARY KEY,revision_hash TEXT NOT NULL,card_json TEXT NOT NULL,updated_at REAL NOT NULL);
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


def _with_project_overview(tmp_path):
    root, db = _index(tmp_path)
    source = b"def approve(invoice):\n    if not invoice.paid:\n        raise ValueError()\n"
    (root / "invoices.py").write_bytes(source)
    model = "deterministic"
    digest = hashlib.sha256(source).hexdigest()
    key = path_file_card_key(digest, model, str(root), "invoices.py")
    with closing(sqlite3.connect(db)) as con, con:
        con.row_factory = sqlite3.Row
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), "invoices.py", digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "{}", model))
        rows = con.execute(
            """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
               FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key
               WHERE f.root=? ORDER BY f.path""", (str(root),),
        ).fetchall()
        inventory = _project_business_logic_evidence(
            str(root), rows, total_files=2, max_evidence=64, per_file_limit=64,
        )
        evidence = {item["source"]["path"]: item["id"] for item in inventory["evidence"]}
        assert set(evidence) == {"orders.py", "invoices.py"}
        draft = _validated_project_business_logic({
            "summary": "Order and invoice require payment before shipping.",
            "summary_evidence_ids": [evidence["orders.py"], evidence["invoices.py"]],
            "rules": [
                {"statement": "Both order and invoice must be paid before shipping.",
                 "evidence_ids": [evidence["orders.py"], evidence["invoices.py"]]},
                {"statement": "Invoice approval requires the invoice to be paid.",
                 "evidence_ids": [evidence["invoices.py"]]},
            ],
            "processes": [], "entities": [], "relationships": [],
        }, inventory)
        assert draft["status"] == "generated_draft"
        assert len(draft["rules"]) == 2 and draft["summary"]
        con.execute(
            "INSERT INTO project_cards VALUES(?,?,?,?)",
            (str(root), "synthetic-project-revision", json.dumps({"business_logic": draft}), 0.0),
        )
    return root, db, draft


def _overview_section(report):
    return report.split("## Project-wide cited draft\n", 1)[1].split("\n## ", 1)[0]


def test_export_includes_current_project_wide_cross_file_draft_without_inflating_file_coverage(tmp_path, capsys):
    root, db, draft = _with_project_overview(tmp_path)
    original = hashlib.sha256(db.read_bytes()).digest()
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    report = capsys.readouterr().out
    overview = _overview_section(report)
    assert "Generated draft — review required." in overview
    assert "Both order and invoice must be paid before shipping." in overview
    assert "Order and invoice require payment before shipping." in overview
    assert "orders.py:L" in overview and "invoices.py:L" in overview
    assert f"Current matching excerpts in the bounded project draft: {len(draft['evidence'])}" in overview
    assert "Source files with matching excerpts in that draft: 2" in overview
    assert "Recorded generation window (historical, not a current inventory): 2 source files" in overview
    assert "[Project-wide draft and evidence](#business-project-draft)" in report
    assert "Files with current cached synthesis: 1" in report
    assert "Indexed files inspected: 2" in report
    assert hashlib.sha256(db.read_bytes()).digest() == original


def test_export_project_wide_draft_only_keeps_claims_with_all_current_citations(tmp_path, capsys):
    root, db, draft = _with_project_overview(tmp_path)
    (root / "orders.py").write_text("def ship(order):\n    return order\n", encoding="utf-8")
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    report = capsys.readouterr().out
    overview = _overview_section(report)
    assert "Partial cited draft — review required." in overview
    assert "Some stored draft evidence is stale or unavailable" in overview
    assert "Stale or unavailable stored excerpts:" in overview
    assert "Both order and invoice must be paid before shipping." not in report
    assert "Order and invoice require payment before shipping." not in report
    assert "Invoice approval requires the invoice to be paid." in overview
    assert "invoices.py:L" in overview and "orders.py:L" not in overview
    assert "Source files with matching excerpts in that draft: 1" in overview
    assert "Recorded generation window (historical, not a current inventory): 2 source files" in overview
    assert "Files with current cached synthesis: 0" in report
    with closing(sqlite3.connect(db)) as con:
        stored = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (str(root),)).fetchone()[0])
        assert stored["business_logic"] == draft


@pytest.mark.parametrize("value,message", [
    ("{invalid", "Project card is invalid."),
    pytest.param("x" * (1048576 + 1), "Project card exceeds the bounded export read limit.", id="oversized-card"),
    (json.dumps({"business_logic": {"epistemic_class": "unsupported"}}), "No admitted project-wide generated draft is stored."),
    (json.dumps({"business_logic": {"epistemic_class": "llm_draft", "evidence": []}}), "No current project-wide cited evidence is available."),
])
def test_export_project_overview_unavailable_does_not_replace_per_file_draft(tmp_path, capsys, value, message):
    root, db = _index(tmp_path)
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("INSERT INTO project_cards VALUES(?,?,?,?)", (str(root), "synthetic", value, 0.0))
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    report = capsys.readouterr().out
    assert message in _overview_section(report)
    assert "Order must be paid." in report
    assert "Files with current cached synthesis: 1" in report


def test_export_project_overview_read_is_exact_registered_root(tmp_path, capsys):
    root, db = _index(tmp_path)
    with closing(sqlite3.connect(db)) as con, con:
        foreign = str(tmp_path / "other-project")
        con.execute("INSERT INTO projects VALUES(?)", (foreign,))
        con.execute("INSERT INTO project_cards VALUES(?,?,?,?)", (
            foreign, "synthetic", json.dumps({"business_logic": {"summary": "Foreign draft must not appear."}}), 0.0,
        ))
    assert main(["--root", str(root), "--index-db", str(db)]) == 0
    report = capsys.readouterr().out
    assert "No project-wide synthesis is stored yet." in _overview_section(report)
    assert "Foreign draft must not appear." not in report
    assert "Order must be paid." in report


def test_export_project_overview_reads_one_bounded_snapshot_and_refreshes_once(tmp_path, monkeypatch):
    from local_ai_hub import business_logic_export as exporter

    root, db, draft = _with_project_overview(tmp_path)
    original = exporter._refresh_project_business_logic_freshness
    overview_calls = []

    def recording_refresh(path, value):
        if value.get("summary") == draft["summary"]:
            overview_calls.append(path)
        return original(path, value)

    monkeypatch.setattr(exporter, "_refresh_project_business_logic_freshness", recording_refresh)
    statements = []
    with closing(sqlite3.connect(db)) as con:
        con.row_factory = sqlite3.Row
        con.set_trace_callback(statements.append)
        report = "".join(iter_business_logic_report(con, str(root)))
    assert "Both order and invoice must be paid before shipping." in _overview_section(report)
    reads = [statement for statement in statements if "FROM project_cards WHERE root=" in statement]
    assert len(reads) == 1
    assert "1048576" in reads[0]
    assert overview_calls == [str(root)]
