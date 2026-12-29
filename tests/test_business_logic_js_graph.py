from contextlib import closing
import hashlib
import sqlite3
import time

import pytest

from local_ai_hub.business_logic_export import iter_business_logic_report
from local_ai_hub.business_logic_js_graph import project_js_graph
from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.preprocess_card_store import path_file_card_key
from local_ai_hub.preprocess_cards import PreprocessCardsMixin, _project_generation_prompt
from local_ai_hub.repo_knowledge import query_repository_knowledge
from local_ai_hub.treesitter_parser import parse_module_links_batch


def store(tmp_path, sources):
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
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        key = path_file_card_key(digest, "deterministic", str(root), path)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path, digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "deterministic", "{}"))
    return root, con


def test_module_links_are_cited_queryable_and_exported(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "rules.ts": "export function eligible(n: number) { return n > 0; }\nexport const valid = (n: number) => n > 0;\n",
        "orders.ts": ("import { eligible as check, type Thing } from './rules.js';\n"
                      "import * as rules from './rules.js';\n"
                      "export function create(n: number) { return check(n); }\n"
                      "const validate = (n: number) => rules.valid(n);\n"
                      "function shadow(check: Function) { return check(1); }\n"
                      "function nested() { return () => check(1); }\n"
                      "function typed(thing: Thing) { return thing; }\n"),
    })
    with closing(con):
        graph = project_js_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert {(r["source_entity"], r["target_entity"]) for r in graph["relationships"]} == {
            ("orders.ts:create", "rules.ts:eligible"), ("orders.ts:validate", "rules.ts:valid")}
        assert all(len(r["evidence_ids"]) >= 3 for r in graph["relationships"])

        class Preprocessor:
            def project_business_logic_javascript_graph(self, requested_root):
                return project_js_graph(con, requested_root, deadline=time.monotonic() + 15)

        query = "business logic javascript calls"
        overview = query_repository_knowledge({}, {"root": str(root), "query": query})
        draft = attach_project_business_logic_draft(str(root), query, overview, Preprocessor(), limit=1)["business_logic_draft"]
        assert draft["claim_page"]["total"] == 2
        assert "javascript_graph" in draft and "next_query" in draft
        report = "".join(iter_business_logic_report(con, str(root)))
        assert "Cross-file JavaScript and TypeScript calls" in report and "rules.ts:L" in report
        (root / "rules.ts").write_text("export function eligible() { return false; }", encoding="utf-8")
        assert project_js_graph(con, str(root), deadline=time.monotonic() + 15)["status"] == "source_unavailable"


def test_module_graph_excludes_ambiguous_paths_and_syntax_errors(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "rules.ts": "export function check() { return true; }",
        "rules.js": "export function check() { return false; }",
        "main.js": "import { check } from './rules'; function run() { return check(); }",
        "broken.ts": "export function broken( {",
    })
    with closing(con):
        graph = project_js_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert graph["unparsed_files"] == 1 and graph["relationships"] == []
        assert project_js_graph(con, str(root), deadline=time.monotonic() - 1)["status"] == "scan_limit"


def test_directory_import_never_resolves_to_adjacent_file(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "rules.ts": "export function check() { return false; }",
        "rules/index.ts": "export function check() { return true; }",
        "other.ts": "export function check() { return false; }",
        "index.ts": "export function check() { return true; }",
        "root.ts": "import { check } from './'; function run() { return check(); }",
        "orders.ts": "import { check } from './rules/'; function create() { return check(); }",
        "invalid.ts": "import { check } from './other/'; function create() { return check(); }",
    })
    with closing(con):
        graph = project_js_graph(con, str(root), deadline=time.monotonic() + 15)
    assert graph["status"] == "available", graph
    assert [(edge["source_entity"], edge["target_entity"]) for edge in graph["relationships"]] == [
        ("orders.ts:create", "rules/index.ts:check"),
        ("root.ts:run", "index.ts:check"),
    ]
    assert {item["source"]["path"] for item in graph["evidence"]} == {
        "orders.ts", "rules/index.ts", "root.ts", "index.ts",
    }


def test_module_parser_returns_explicit_failure_for_invalid_source():
    pytest.importorskip("tree_sitter_language_pack")
    batch = parse_module_links_batch([("export function (", "typescript")], timeout=15)
    assert batch["status"] == "ok"
    result = batch["results"][0]
    assert result["status"] == "syntax_error" and result["module_links"] is None


def test_module_batch_timeout_only_stops_its_own_worker(monkeypatch):
    from local_ai_hub import treesitter_parser as parser

    class Worker:
        alive = True

        def is_alive(self):
            return self.alive

        def terminate(self):
            self.alive = False

        def join(self, timeout):
            pass

    worker = Worker()

    class Pool:
        _processes = {1: worker}

        def __init__(self, **kwargs):
            self.stopped = False

        def submit(self, *args):
            return self

        def result(self, timeout):
            raise TimeoutError

        def shutdown(self, **kwargs):
            self.stopped = True

    monkeypatch.setattr(parser, "ProcessPoolExecutor", Pool)
    previous = parser._WORKER_DISABLED_CAUSE
    result = parser.parse_module_links_batch([("function f() {}", "javascript")], timeout=1)
    assert result["status"] == "scan_limit" and not worker.alive
    assert parser._WORKER_DISABLED_CAUSE == previous


def test_nonisolated_parser_forwards_full_business_option(monkeypatch):
    from local_ai_hub import treesitter_parser as parser

    monkeypatch.setattr(parser, "_use_isolated_worker", lambda: False)
    monkeypatch.setattr(parser, "_parse_treesitter_internal", lambda text, language, **kwargs: kwargs)
    result = parser.parse_treesitter_with_status("function f() {}", "javascript",
                                                include_business_guards=True, full_business=True)
    assert result["include_business_guards"] is True and result["full_business"] is True


def test_static_class_methods_and_instance_callers(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "rules.ts": ("export class Rules {\n  static valid(n: number) { return n > 0; }\n"
                     "  private static hidden() { return false; }\n}\n"),
        "orders.ts": ("import { Rules } from './rules';\nexport class Orders {\n"
                      "  create(n: number) { return Rules.valid(n); }\n"
                      "  hidden() { return Rules.hidden(); }\n}\n"),
    })
    with closing(con):
        graph = project_js_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            ("orders.ts:Orders.create", "rules.ts:Rules.valid")]
        sources = {item["id"]: item["source"] for item in graph["evidence"]}
        assert any("export class Rules" in sources[i]["quote"] for i in graph["relationships"][0]["evidence_ids"])


def test_default_and_local_named_exports_have_complete_citations(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "rules.ts": ("function check(n: number) { return n > 0; }\n"
                     "export { check as eligible };\nexport default (n: number) => check(n);\n"),
        "orders.ts": ("import validate, { eligible } from './rules';\n"
                      "function create(n: number) { return validate(n); }\n"
                      "function update(n: number) { return eligible(n); }\n"),
    })
    with closing(con):
        graph = project_js_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert {(r["source_entity"], r["target_entity"]) for r in graph["relationships"]} == {
            ("orders.ts:create", "rules.ts:default"), ("orders.ts:update", "rules.ts:eligible")}
        sources = {item["id"]: item["source"] for item in graph["evidence"]}
        alias = next(r for r in graph["relationships"] if r["target_entity"].endswith(":eligible"))
        assert any("export { check as eligible }" in sources[i]["quote"] for i in alias["evidence_ids"])


def test_named_reexports_follow_bounded_chains_and_reject_cycles(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "rules.ts": "export function check(n: number) { return n > 0; }",
        "barrel.ts": "export { check as eligible } from './rules';",
        "public.ts": "export { eligible as validate } from './barrel';",
        "cycle_a.ts": "export { loop } from './cycle_b';",
        "cycle_b.ts": "export { loop } from './cycle_a';",
        "orders.ts": ("import { validate } from './public';\nimport { loop } from './cycle_a';\n"
                      "function create(n: number) { return validate(n); }\n"
                      "function broken(n: number) { return loop(n); }"),
    })
    with closing(con):
        graph = project_js_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            ("orders.ts:create", "rules.ts:check")]
        sources = {item["id"]: item["source"] for item in graph["evidence"]}
        paths = {sources[i]["path"] for i in graph["relationships"][0]["evidence_ids"]}
        assert paths == {"orders.ts", "rules.ts", "barrel.ts", "public.ts"}


def test_project_synthesis_includes_all_source_kinds(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "rules.ts": "export function eligible(n: number) { return n > 0; }\n",
        "barrel.ts": "export { eligible } from './rules';\n",
        "orders.ts": "import { eligible } from './barrel';\nexport function create(n: number) {\n  return eligible(n);\n}\n",
        "rules.py": "def valid(n):\n    return n > 0\n",
        "orders.py": "from rules import valid\ndef make(n):\n    return valid(n)\n",
        "tables.sql": "CREATE TABLE orders (id INTEGER);",
        "views.sql": "CREATE VIEW sales AS SELECT id FROM orders;",
        "Cargo.toml": '[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": "pub mod rules;\npub mod orders;\n",
        "src/rules.rs": "pub fn valid() -> bool { true }\n",
        "src/orders.rs": "use crate::rules::valid;\npub fn create() -> bool { valid() }\n",
        "Rules.cs": "namespace Shop;\npublic static class Rules {\n public static bool Valid() => true;\n}",
        "Orders.cs": "namespace Shop;\npublic class Orders {\n public bool Create() => Rules.Valid();\n}",
        "go.mod": "module example.com/shop\n\ngo 1.24\n",
        "rules/rules.go": "package rules\nfunc Valid() bool { return true }\n",
        "orders/orders.go": 'package orders\nimport r "example.com/shop/rules"\nfunc Create() bool { return r.Valid() }\n',
    })
    database = tmp_path / "index.sqlite"
    with closing(con), closing(sqlite3.connect(database)) as saved:
        con.commit()
        con.backup(saved)
        rows = con.execute("""SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
                              FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key
                              WHERE f.root=? ORDER BY f.path""", (str(root),)).fetchall()

        class Preprocessor(PreprocessCardsMixin):
            def _read_connection(self, *, deadline):
                connection = sqlite3.connect(database)
                connection.row_factory = sqlite3.Row
                return connection

        inventory = Preprocessor()._project_business_inventory_with_links(str(root), rows, len(rows), 48)
        assert {item.get("retrieval_hint") for item in inventory["evidence"]} >= {
            "direct_python_link", "direct_sql_link", "direct_javascript_link", "direct_csharp_link",
            "direct_rust_link", "direct_go_link"}
        _, supplied = _project_generation_prompt({}, {}, [], inventory)
        assert supplied == {item["id"] for item in inventory["evidence"]}
        assert any(item["source"]["path"] == "barrel.ts" and item.get("retrieval_hint") == "direct_javascript_link"
                   for item in inventory["evidence"])
