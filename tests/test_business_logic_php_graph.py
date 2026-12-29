from contextlib import closing
import hashlib
import os
import sqlite3
import time

import pytest

from local_ai_hub.business_logic_php_graph import project_php_graph
from local_ai_hub.preprocess_card_store import path_file_card_key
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
        CREATE TABLE project_cards(root TEXT PRIMARY KEY,card_json TEXT);
        CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT);
    """)
    con.execute("INSERT INTO projects VALUES(?)", (str(root),))
    for path, content in sources.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8")
        file.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        key = path_file_card_key(digest, "deterministic", str(root), path)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path, digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "deterministic", "{}"))
    return root, con


RULE = r"""<?php
namespace App\Service;
final class Eligibility {
    public static function check($order): bool { return true; }
    private static function secret(): bool { return false; }
    public function instance(): bool { return true; }
}
"""
CALLER = r"""<?php
namespace App\Controller;
use App\Service\Eligibility as Policy;
class OrdersController extends AppController {
    public function approve($order) {
        Policy::check($order);
        \App\Service\Eligibility::check($order);
    }
}
"""


def scan(root, con):
    return project_php_graph(con, str(root), deadline=time.monotonic() + 15)


def test_php_parser_worker_accepts_explicit_imports_and_empty_source():
    result = parse_module_links_batch([(CALLER, "php"), ("", "php")], timeout=15)
    assert result["status"] == "ok", result
    assert result["results"][0]["status"] == "ok", result
    assert result["results"][1]["module_links"] == {"types": [], "callers": []}
    caller = result["results"][0]["module_links"]["callers"][0]
    assert caller["type"] == r"App\Controller\OrdersController"
    assert caller["calls"] == [
        {"target": r"App\Service\Eligibility", "method": "check", "span": [6, 6], "import_span": [3, 3]},
        {"target": r"App\Service\Eligibility", "method": "check", "span": [7, 7], "import_span": None},
    ]


def test_explicit_alias_and_absolute_static_references_have_literal_citations(tmp_path):
    root, con = store(tmp_path, {
        "src/Service/Eligibility.php": RULE,
        "src/Controller/OrdersController.php": CALLER,
        "src/Empty.php": "",
        "tests/Ignored.php": r"<?php namespace App\Service; class Eligibility {}",
    })
    with closing(con):
        before = con.total_changes
        graph = scan(root, con)
        assert graph["status"] == "available", graph
        assert graph["scanned_files"] == 3 and graph["unparsed_files"] == 0
        assert con.total_changes == before
        expected_source = r"src/Controller/OrdersController.php:App\Controller\OrdersController::approve"
        expected_target = r"src/Service/Eligibility.php:App\Service\Eligibility::check"
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            (expected_source, expected_target), (expected_source, expected_target),
        ]
        citations = {item["id"]: item["source"] for item in graph["evidence"]}
        assert all(r["source_candidate"] is True and "Verify runtime and business meaning." in r["statement"]
                   for r in graph["relationships"])
        first, second = [set((citations[key]["path"], citations[key]["start_line"]) for key in r["evidence_ids"])
                         for r in graph["relationships"]]
        assert ("src/Controller/OrdersController.php", 3) in first  # explicit import
        assert ("src/Controller/OrdersController.php", 3) not in second
        assert ("src/Controller/OrdersController.php", 6) in first
        assert ("src/Controller/OrdersController.php", 7) in second
        assert {("src/Service/Eligibility.php", 2), ("src/Service/Eligibility.php", 3),
                ("src/Service/Eligibility.php", 4)} <= first
        for item in citations.values():
            data = (root / item["path"]).read_bytes()
            assert item["content_digest"] == hashlib.sha256(data).hexdigest()
            assert item["quote"] in data.decode("utf-8")
            lines = data.decode("utf-8").split("\n")
            assert item["quote"] == "\n".join(lines[item["start_line"] - 1:item["end_line"]]).removesuffix("\r")
        again = scan(root, con)
        assert again == graph


@pytest.mark.parametrize("bracketed", [False, True])
def test_namespace_sections_do_not_share_aliases_and_case_matches_php(tmp_path, bracketed):
    if bracketed:
        source = r"""<?php
namespace App\First {
    use App\Service\Eligibility as Policy;
    class First { public function run($x) { policy::CHECK($x); } }
}
namespace App\Second {
    use App\Other\Eligibility as Policy;
    class Second { public function run($x) { Policy::check($x); } }
}
namespace App\Third {
    class Third { public function run($x) { Policy::check($x); } }
}
"""
    else:
        source = r"""<?php
namespace App\First;
use App\Service\Eligibility as Policy;
class First { public function run($x) { policy::CHECK($x); } }
namespace App\Second;
use App\Other\Eligibility as Policy;
class Second { public function run($x) { Policy::check($x); } }
namespace App\Third;
class Third { public function run($x) { Policy::check($x); } }
"""
    root, con = store(tmp_path, {"First.php": RULE, "Other.php": RULE.replace(r"App\Service", r"App\Other"),
                                 "Calls.php": source})
    with closing(con):
        graph = scan(root, con)
        assert graph["status"] == "available", graph
        assert {(r["source_entity"], r["target_entity"]) for r in graph["relationships"]} == {
            (r"Calls.php:App\First\First::run", r"First.php:App\Service\Eligibility::check"),
            (r"Calls.php:App\Second\Second::run", r"Other.php:App\Other\Eligibility::check"),
        }


def test_nonliteral_unqualified_inherited_callable_and_nonpublic_targets_are_not_inferred(tmp_path):
    source = r"""<?php
namespace App\Controller;
use App\Service\Eligibility as Policy;
use function App\Service\check as FunctionOnly;
use const App\Service\NAME as ConstOnly;
class OrdersController {
    public function approve($order, $dynamic, $provider) {
        Policy::$dynamic();
        $provider::check($order);
        Policy::check(...);
        Policy::secret();
        Policy::instance();
        Policy::missing();
        self::check($order);
        static::check($order);
        parent::check($order);
        namespace\Eligibility::check($order);
        Eligibility::check($order);
        FunctionOnly::check($order);
        ConstOnly::check($order);
        $provider->check($order);
        $callback = function() { Policy::check(1); };
        $arrow = fn() => Policy::check(2);
        Policy::check($order);
    }
}
"""
    root, con = store(tmp_path, {"Rules.php": RULE, "Calls.php": source})
    with closing(con):
        graph = scan(root, con)
        assert graph["status"] == "available", graph
        assert len(graph["relationships"]) == 1
        relation = graph["relationships"][0]
        sources = {i["id"]: i["source"] for i in graph["evidence"]}
        assert any("Policy::check($order);" in sources[key]["quote"] and sources[key]["start_line"] == 24
                   for key in relation["evidence_ids"])


@pytest.mark.parametrize("extra", [
    r"<?php namespace App\Service; class ELIGIBILITY { public static function check() {} }",
    r"<?php namespace App\Service; if (true) { class Eligibility { public static function check() {} } }",
    r"<?php namespace App\Service; interface Eligibility { public static function check(); }",
])
def test_duplicate_or_nonclass_declarations_make_static_target_ambiguous(tmp_path, extra):
    root, con = store(tmp_path, {"Rules.php": RULE, "Duplicate.php": extra, "Calls.php": CALLER})
    with closing(con):
        graph = scan(root, con)
        assert graph["status"] == "available", graph
        assert graph["relationships"] == graph["evidence"] == []


def test_duplicate_aliases_and_unmodeled_group_imports_do_not_guess(tmp_path):
    source = r"""<?php
namespace App\One {
    use App\Service\Eligibility as Policy;
    use App\Other\SomeClass as policy;
    class One { function run($x) { Policy::check($x); } }
}
namespace App\Two {
    use App\Service\Eligibility as Policy;
    use App\Group\{Other, Another};
    class Two { function run($x) { Policy::check($x); \App\Service\Eligibility::check($x); } }
}
"""
    root, con = store(tmp_path, {"Rules.php": RULE, "Calls.php": source})
    with closing(con):
        graph = scan(root, con)
        assert graph["status"] == "available", graph
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            (r"Calls.php:App\Two\Two::run", r"Rules.php:App\Service\Eligibility::check")]
        assert not any("use App\\Service" in row["source"]["quote"] for row in graph["evidence"])


@pytest.mark.parametrize(("broken", "status"), [
    ("<?php class {", "source_incomplete"),
    ("<?php namespace A; class First {} namespace B { class Second {} }", "parser_unavailable"),
])
def test_partial_or_mixed_namespace_parse_never_claims_unique_target(tmp_path, broken, status):
    root, con = store(tmp_path, {"Rules.php": RULE, "Calls.php": CALLER, "Broken.php": broken})
    with closing(con):
        result = scan(root, con)
        assert result["status"] == status and result["unparsed_files"] == 1
        assert result["relationships"] == result["evidence"] == []


def test_index_path_identity_and_current_source_digest_are_required(tmp_path):
    root, con = store(tmp_path, {"Rules.php": RULE, "Calls.php": CALLER})
    with closing(con):
        assert len(scan(root, con)["relationships"]) == 2
        (root / "Rules.php").write_bytes(RULE.replace("true", "TRUE").encode())
        assert scan(root, con)["status"] == "source_unavailable"
        (root / "Rules.php").write_bytes(RULE.encode())
        bad = con.execute("SELECT card_key FROM file_refs WHERE path='Calls.php'").fetchone()[0]
        con.execute("UPDATE file_refs SET card_key=? WHERE path='Rules.php'", (bad,))
        result = scan(root, con)
        assert result["status"] == "source_unavailable" and not result["relationships"]


@pytest.mark.parametrize("stable_ctime", [False, True])
def test_post_parse_same_length_source_replacement_is_not_published(tmp_path, monkeypatch, stable_ctime):
    from local_ai_hub import business_logic_php_graph as module
    root, con = store(tmp_path, {"Rules.php": RULE, "Calls.php": CALLER})
    if stable_ctime:
        # Simulate platforms where ctime records creation, even when running on Unix.
        from local_ai_hub import business_graph_sources
        identity = business_graph_sources._identity
        monkeypatch.setattr(business_graph_sources, "_identity", lambda info: (*identity(info)[:4], 0))
    original = module.parse_module_links_batch
    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        path = root / "Rules.php"
        before = path.stat()
        path.write_bytes(RULE.replace("true", "TRUE").encode())
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        return result
    monkeypatch.setattr(module, "parse_module_links_batch", changed)
    with closing(con):
        result = scan(root, con)
        assert result["status"] == "source_unavailable"
        assert result["relationships"] == result["evidence"] == []


def test_bounded_scan_never_reports_partial_relationships(tmp_path, monkeypatch):
    from local_ai_hub import business_logic_php_graph as module
    root, con = store(tmp_path, {"Rules.php": RULE, "Calls.php": CALLER})
    with closing(con):
        for name, value in (("_MAX_FILES", 1), ("_MAX_FILE_BYTES", 32),
                            ("_MAX_TOTAL_BYTES", 32), ("_MAX_RELATIONSHIPS", 1)):
            with monkeypatch.context() as patch:
                patch.setattr(module, name, value)
                result = scan(root, con)
                assert result["status"] == "scan_limit", (name, result)
                assert result["relationships"] == result["evidence"] == []
        assert project_php_graph(con, str(root), deadline=time.monotonic() - 1)["status"] == "scan_limit"


def test_utf8_crlf_citations_preserve_literal_source_bytes(tmp_path):
    caller = CALLER.replace("namespace App", "// Přístup – scope\nnamespace App").replace("\n", "\r\n")
    root, con = store(tmp_path, {"Rules.php": RULE.replace("\n", "\r\n"), "Calls.php": caller})
    with closing(con):
        graph = scan(root, con)
        assert graph["status"] == "available", graph
        assert len(graph["relationships"]) == 2
        for row in graph["evidence"]:
            source = row["source"]
            raw = (root / source["path"]).read_bytes()
            assert source["quote"].encode() in raw
            assert hashlib.sha256(raw).hexdigest() == source["content_digest"]


def test_implicit_short_alias_from_explicit_import_and_declared_method_case(tmp_path):
    caller = CALLER.replace(" as Policy", "").replace("Policy::check", "Eligibility::CHECK")
    root, con = store(tmp_path, {"Rules.php": RULE.replace("public static function", "PUBLIC STATIC function"),
                                 "Calls.php": caller})
    with closing(con):
        graph = scan(root, con)
        assert graph["status"] == "available", graph
        assert len(graph["relationships"]) == 2
        assert all(r["target_entity"] == r"Rules.php:App\Service\Eligibility::check" for r in graph["relationships"])


def _storage_fixture(root, con, database):
    from local_ai_hub.preprocess_storage import PreprocessStorageMixin
    with closing(sqlite3.connect(database)) as target:
        con.commit()
        con.backup(target)

    class Storage(PreprocessStorageMixin):
        def _root(self, requested_root):
            assert requested_root == str(root)
            return requested_root

        def _read_connection(self, *, deadline=None):
            assert deadline is not None and time.monotonic() < deadline
            connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            return connection

    return Storage()


def test_php_knowledge_query_storage_http_paging_and_discovery(tmp_path):
    from local_ai_hub.agent_instruction_contracts import business_logic_discovery_hint
    from local_ai_hub.business_logic_commands import business_logic_command
    from local_ai_hub.http_routes_post import attach_project_business_logic_draft
    from local_ai_hub.operation_contracts import operation_input_schema, validate_operation_arguments
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    query = "business logic php calls"
    assert business_logic_command(query) == ("php_graph", (0, None))
    assert business_logic_command("PHP volání obchodní logiky") == ("php_graph", (0, None))
    assert business_logic_command("PHP volani obchodni logiky page 1 " + "A" * 64) == ("php_graph", (1, "a" * 64))
    assert business_logic_command(query + " page 1") is None
    assert 'query="business logic php calls"' in business_logic_discovery_hint(["knowledge_query"])
    assert "php calls" not in business_logic_discovery_hint(["preprocess_status"])
    root, con = store(tmp_path, {"Rules.php": RULE, "Calls.php": CALLER})
    with closing(con):
        storage = _storage_fixture(root, con, tmp_path / "synthetic-index.sqlite")
        graph = storage.project_business_logic_php_graph(str(root))
        assert graph["status"] == "available" and len(graph["relationships"]) == 2
        arguments = {"root": str(root), "query": query, "limit": 1}
        assert validate_operation_arguments("local_ai_repo", "knowledge_query", arguments) is None
        schema = operation_input_schema("local_ai_repo", "knowledge_query")
        assert schema["properties"]["query"]["type"] == "string" and schema["properties"]["limit"]["maximum"] == 8

        def query_draft(text):
            overview = query_repository_knowledge({}, {"root": str(root), "query": text})
            assert overview["query_mode"] == "business_logic_overview"
            return attach_project_business_logic_draft(str(root), text, overview, storage, limit=1)["business_logic_draft"]

        first = query_draft(query)
        assert first["epistemic_class"] == "source_observation"
        assert first["freshness"] == "matching_sources"
        assert first["php_graph"] == {"scanned_files": 2, "unparsed_files": 0}
        assert first["claim_page"] == {"offset": 0, "count": 1, "total": 2, "revision": graph["revision"]}
        assert first["relationships"] == graph["relationships"][:1]
        assert {item["id"] for item in first["evidence"]} == set(first["relationships"][0]["evidence_ids"])
        second = query_draft(first["next_query"])
        assert second["claim_page"]["offset"] == 1 and second["claim_page"]["count"] == 1
        assert second["relationships"] == graph["relationships"][1:]
        assert second["previous_query"].startswith(query + " page 0 ")
        changed = query_draft(query + " page 1 " + "0" * 64)
        assert changed == {"status": "catalog_changed", "restart_query": query}

        # Exercise the actual existing MCP knowledge-query source branch with
        # only its transport replaced by the synthetic current HTTP/storage path.
        import ast
        import inspect
        from types import SimpleNamespace
        from local_ai_hub import mcp_tools_repo
        module = ast.parse(inspect.getsource(mcp_tools_repo))
        branches = [node for node in ast.walk(module) if isinstance(node, ast.If)
                    and isinstance(node.test, ast.Compare) and isinstance(node.test.left, ast.Name)
                    and node.test.left.id == "action" and len(node.test.comparators) == 1
                    and isinstance(node.test.comparators[0], ast.Constant)
                    and node.test.comparators[0].value == "knowledge_query"
                    and any(isinstance(child, ast.Constant) and child.value == "/api/repo/knowledge/query"
                            for child in ast.walk(node))]
        assert len(branches) == 1
        function = ast.parse("def invoke(root, query, limit, explicit_limit, services_module, _post): pass").body[0]
        function.body = branches[0].body
        isolated = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
        namespace = {"__package__": "local_ai_hub"}
        exec(compile(isolated, mcp_tools_repo.__file__, "exec"), namespace)
        calls = []
        def transport(endpoint, payload, **kwargs):
            calls.append((endpoint, payload, kwargs))
            overview = query_repository_knowledge({}, payload)
            return attach_project_business_logic_draft(str(root), payload["query"], overview, storage, limit=payload["limit"])
        def compact(result, profile, *, extra_fields):
            assert profile == "architecture" and "business_logic_draft" in extra_fields
            return result
        service = SimpleNamespace(_compact=compact, _timeout=lambda _kind: 180.0)
        sdk = namespace["invoke"](str(root), query, 4, False, service, transport)
        assert calls == [("/api/repo/knowledge/query", {"root": str(root), "query": query, "limit": 8}, {"timeout": 180.0})]
        assert sdk["business_logic_draft"]["relationships"] == graph["relationships"]
        (root / "Rules.php").write_bytes(RULE.replace("true", "TRUE").encode())
        denied = query_draft(query)
        assert denied == {"status": "source_unavailable", "generation_method": "php_graph_unavailable"}


def test_project_inventory_preserves_complete_php_citation_groups_and_report(tmp_path):
    from local_ai_hub.business_logic_export import iter_business_logic_report
    from local_ai_hub.preprocess_cards import (PROJECT_PROMPT_VERSION, PreprocessCardsMixin,
        _source_business_logic_candidates)

    root, con = store(tmp_path, {"Rules.php": RULE, "Calls.php": CALLER})
    with closing(con):
        storage = _storage_fixture(root, con, tmp_path / "synthetic-index.sqlite")
        rows = con.execute(
            """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
               FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
               WHERE f.root=? ORDER BY f.path""", (str(root),)
        ).fetchall()
        before = con.total_changes
        graph = scan(root, con)
        expected = {item["id"]: item["source"] for item in graph["evidence"]}
        exact_groups = [{str(expected[ident]) for ident in relation["evidence_ids"]}
                        for relation in graph["relationships"]]
        inventory = PreprocessCardsMixin._project_business_inventory_with_links(storage, str(root), rows, len(rows), 32)
        assert inventory["coverage"]["php_link_scan"] == "available"
        groups = {}
        for item in inventory["evidence"]:
            if item.get("retrieval_hint") == "direct_php_link":
                groups.setdefault(item["source_relation_id"], []).append(item)
        assert groups
        assert all({str(item["source"]) for item in group} in exact_groups for group in groups.values())
        draft = _source_business_logic_candidates(inventory)
        php_relations = [r for r in draft["relationships"] if "::" in r["source_entity"]]
        assert php_relations and all(r["source_candidate"] is True for r in php_relations)
        assert all(any(set(r["evidence_ids"]) == {item["id"] for item in group}
                       for group in groups.values()) for r in php_relations)
        assert PROJECT_PROMPT_VERSION == 40  # Do not force global old-card regeneration.

        report = "".join(iter_business_logic_report(con, str(root)))
        php = report.split("## Cross-file PHP static references", 1)[1]
        assert "runtime/autoload and business meaning are not verified" in php
        assert r"Calls.php:App\\Controller\\OrdersController::approve → Rules.php:App\\Service\\Eligibility::check" in php  # Markdown-escaped backslashes
        assert "Calls.php:L3" in php and "Rules.php:L4" in php
        assert con.total_changes == before


def test_malformed_worker_module_inventory_is_unavailable_not_partial(tmp_path, monkeypatch):
    from local_ai_hub import business_logic_php_graph as module
    root, con = store(tmp_path, {"Rules.php": RULE, "Calls.php": CALLER})
    original = module.parse_module_links_batch
    def malformed(*args, **kwargs):
        result = original(*args, **kwargs)
        result["results"][0] = {"status": "ok", "module_links": {"imports": [], "exports": [], "callers": []}}
        return result
    monkeypatch.setattr(module, "parse_module_links_batch", malformed)
    with closing(con):
        result = scan(root, con)
        assert result["status"] == "parser_unavailable" and result["parser_failed_files"] == 1
        assert result["relationships"] == result["evidence"] == []


def test_private_like_literal_on_call_line_is_not_exposed(tmp_path):
    caller = CALLER.replace("Policy::check($order);", "Policy::check($order); $password = 'synthetic-only';")
    root, con = store(tmp_path, {"Rules.php": RULE, "Calls.php": caller})
    with closing(con):
        graph = scan(root, con)
        assert graph["status"] == "available", graph
        assert len(graph["relationships"]) == 1
        assert all("synthetic-only" not in row["source"]["quote"] for row in graph["evidence"])
