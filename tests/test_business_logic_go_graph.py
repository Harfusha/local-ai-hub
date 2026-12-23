from contextlib import closing
import hashlib
import sqlite3
import time

import pytest

from local_ai_hub.business_logic_commands import business_logic_command
from local_ai_hub.business_logic_export import iter_business_logic_report
from local_ai_hub.business_logic_go_graph import project_go_graph
from local_ai_hub.preprocess_card_store import path_file_card_key
from local_ai_hub.treesitter_parser import parse_module_links_batch


def test_go_calls_resolve_same_module_exports_with_source_citations(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root = tmp_path / "project"
    root.mkdir()
    sources = {
        "go.mod": "module example.com/shop\n\ngo 1.24\n",
        "rules/rules.go": 'package rules\nfunc Valid(n int) bool { return n > 0 }\n',
        "orders/orders.go": ('package orders\nimport r "example.com/shop/rules"\n'
                             'func Create(n int) bool { return r.Valid(n) }\n'),
    }
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("CREATE TABLE projects(root TEXT); CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT); CREATE TABLE content_cards(card_key TEXT,card_json TEXT,model TEXT); CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT);")
    con.execute("INSERT INTO projects VALUES(?)", (str(root),))
    for path, content in sources.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        key = path_file_card_key(digest, "deterministic", str(root), path)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path, digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "{}", "deterministic"))
    with closing(con):
        graph = project_go_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            ("orders/orders.go:Create", "rules/rules.go:Valid")
        ]
        sources_by_id = {item["id"]: item["source"] for item in graph["evidence"]}
        assert {sources_by_id[i]["path"] for i in graph["relationships"][0]["evidence_ids"]} == {
            "go.mod", "orders/orders.go", "rules/rules.go"}
        assert business_logic_command("Go volání obchodní logiky")[0] == "go_graph"
        report = "".join(iter_business_logic_report(con, str(root)))
        assert "## Cross-file Go calls" in report
        assert "orders/orders.go:Create → rules/rules.go:Valid" in report
        assert "go.mod:L1" in report


def test_go_default_import_uses_declared_package_name(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    parsed = parse_module_links_batch([('package orders\nimport "example.com/shop/logic_impl"\n'
                                       'func Create() bool { return rules.Valid() }\n', "go")], timeout=10)
    assert parsed["results"][0]["module_links"]["imports"] == [
        {"path": "example.com/shop/logic_impl", "alias": None, "line": [2, 2]}]
    assert parsed["results"][0]["module_links"]["functions"][0]["calls"] == [
        {"alias": "rules", "name": "Valid", "line": [3, 3]}]
    target_parsed = parse_module_links_batch([("package rules\nfunc Valid() bool { return true }\n", "go")], timeout=10)
    assert target_parsed["results"][0]["module_links"]["package"] == "rules"
    root = tmp_path / "project"
    root.mkdir()
    sources = {
        "go.mod": "module example.com/shop\n\ngo 1.24\n",
        "logic_impl/rules.go": "package rules\nfunc Valid() bool { return true }\n",
        "validation/validation.go": "package validation\nfunc Enabled() bool { return true }\n",
        "orders/orders.go": ('package orders\nimport "example.com/shop/logic_impl"\n'
                             'func Create() bool { return rules.Valid() }\n'),
        "orders/dot_order.go": ('package orders\nimport . "example.com/shop/validation"\n'
                                'func Validate() bool { return Enabled() }\n'),
    }
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("CREATE TABLE projects(root TEXT); CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT); CREATE TABLE content_cards(card_key TEXT,model TEXT);")
    con.execute("INSERT INTO projects VALUES(?)", (str(root),))
    for path, content in sources.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        key = path_file_card_key(digest, "deterministic", str(root), path)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path, digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?)", (key, "deterministic"))
    with closing(con):
        graph = project_go_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert {(r["source_entity"], r["target_entity"]) for r in graph["relationships"]} == {
            ("orders/orders.go:Create", "logic_impl/rules.go:Valid"),
            ("orders/dot_order.go:Validate", "validation/validation.go:Enabled"),
        }


def test_go_method_body_links_direct_imported_business_function(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root = tmp_path / "project"
    root.mkdir()
    sources = {
        "go.mod": "module example.com/shop\n\ngo 1.24\n",
        "rules/rules.go": "package rules\nfunc Valid(n int) bool { return n > 0 }\n",
        "orders/orders.go": ('package orders\nimport r "example.com/shop/rules"\n'
                             'type Order struct{}\n'
                             'func (o *Order) Create(n int) bool { return r.Valid(n) }\n'
                             'func (o *Order) Valid(n int) bool { return n > 0 }\n'
                             'func (r *Order) Existing(n int) bool { return r.Valid(n) }\n'),
    }
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("CREATE TABLE projects(root TEXT); CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT); CREATE TABLE content_cards(card_key TEXT,card_json TEXT,model TEXT);")
    con.execute("INSERT INTO projects VALUES(?)", (str(root),))
    for path, content in sources.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        key = path_file_card_key(digest, "deterministic", str(root), path)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path, digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "{}", "deterministic"))
    with closing(con):
        graph = project_go_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            ("orders/orders.go:Order.Create", "rules/rules.go:Valid")]


def test_go_graph_omits_ambiguous_duplicate_exports(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root = tmp_path / "project"
    root.mkdir()
    sources = {
        "go.mod": "module example.com/shop\n\ngo 1.24\n",
        "rules/a.go": "package rules\nfunc Valid(n int) bool { return n > 0 }\n",
        "rules/b.go": "package rules\nfunc Valid(n int) bool { return n != 0 }\n",
        "orders/orders.go": ('package orders\nimport r "example.com/shop/rules"\n'
                             'func Create(n int) bool { return r.Valid(n) }\n'),
    }
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("CREATE TABLE projects(root TEXT); CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT); CREATE TABLE content_cards(card_key TEXT,card_json TEXT,model TEXT);")
    con.execute("INSERT INTO projects VALUES(?)", (str(root),))
    for path, content in sources.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        key = path_file_card_key(digest, "deterministic", str(root), path)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path, digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "{}", "deterministic"))
    with closing(con):
        graph = project_go_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert graph["relationships"] == []
