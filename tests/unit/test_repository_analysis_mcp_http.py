import asyncio
import cProfile
import hashlib
import json
import sqlite3
import subprocess
import threading
from contextlib import closing
from types import SimpleNamespace
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_ai_hub import http_server, mcp_server
from local_ai_hub.app import LocalAIApp
from local_ai_hub.client import HubClient
from local_ai_hub.features import FeatureSet
from local_ai_hub.service_coordination import ServiceCoordinationMixin


def _http_json(url, payload=None):
    request = Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                      headers={"Content-Type": "application/json"} if payload is not None else {})
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, json.load(response)


def test_repository_analysis_on_isolated_git_project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "alpha.py").write_text("import beta\n\ndef calculate(x):\n    return x + 1\n", encoding="utf-8")
    (root / "beta.py").write_text("import alpha\n", encoding="utf-8")
    (root / "gamma.py").write_text("from alpha import calculate\n\ndef invoke():\n    return calculate(1)\n", encoding="utf-8")
    (root / "polymorphism.py").write_text("class Parent:\n    pass\n\nclass Child(Parent):\n    pass\n", encoding="utf-8")
    (root / "requirements.txt").write_text("example-package==1.0.0\n", encoding="utf-8")
    with closing(sqlite3.connect(root / "fixture.sqlite")) as db:
        db.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        db.execute("CREATE INDEX items_name ON items(name)")
        db.commit()
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True, timeout=10)
    subprocess.run(["git", "-C", str(root), "add", "--", "."], check=True, capture_output=True, timeout=10)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={root / '.git' / 'no-hooks'}",
                    "commit", "-qm", "Initial fixture"], check=True, capture_output=True, timeout=10)
    seen_posts = set()

    class RecordingHandler(http_server.Handler):
        def do_POST(self):
            seen_posts.add(self.path.split("?", 1)[0])
            return super().do_POST()

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), RecordingHandler)
    config = tmp_path / "hub.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n'
        '[server]\nbind="127.0.0.1"\n'
        f'port={server.server_address[1]}\n'
        f'state_dir={json.dumps(str(tmp_path / "state"))}\n'
        'auto_start_ollama=false\n'
        '[ollama]\nenabled=false\n'
        '[smart_ollama]\nenabled=false\n'
        '[background_gpu]\nenabled=false\n'
        '[preprocessing]\nenabled=false\n'
        '[code_intelligence]\nenabled=false\nserena_enabled=false\n'
        '[prewarm]\nenabled=false\n'
        '[setup]\ninstall_optional_tools=false\n'
        '[models]\nallow_hf_downloads=false\n'
        '[telemetry]\nmode="full"\n'
        '[dependency_audit]\nosv_enabled=false\n'
        f'[security]\nallowed_roots={json.dumps([str(root)])}\n',
        encoding="utf-8",
    )
    app = None
    thread = None
    client = None
    try:
        app = LocalAIApp(str(config))
        monkeypatch.setattr(http_server, "APP", app)
        monkeypatch.setattr(mcp_server, "CFG", app.config)
        monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"repo": True}}))
        monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", None)
        monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)
        client = HubClient(auto_start=False)
        client._http_port = server.server_address[1]
        client.base_url = f"http://127.0.0.1:{client._http_port}"
        monkeypatch.setattr(mcp_server, "CLIENT", client)
        indexed = app.code_index.update_files_batch(str(root), ["alpha.py", "beta.py", "gamma.py", "polymorphism.py"])
        assert indexed["success"] is True, indexed
        monkeypatch.setattr(app.external_tools, "code_index", app.code_index)
        monkeypatch.setattr(app.external_tools, "serena_enabled", False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        state_db = tmp_path / "state" / "agent_state.sqlite"
        with closing(sqlite3.connect(state_db)) as db:
            db.execute("CREATE TABLE fixture_query_rows (number INTEGER)")
            db.executemany("INSERT INTO fixture_query_rows VALUES (?)", ((n,) for n in range(101)))
            db.commit()
        db_query = "SELECT number FROM fixture_query_rows ORDER BY number"
        with urlopen(f"{client.base_url}/api/db/query?{urlencode({'db': 'agent_state', 'query': db_query})}", timeout=15) as response:
            queried = json.load(response)
        assert queried["success"] and queried["count"] == 100 and queried["truncated"], queried
        assert queried["rows"][0] == [0] and queried["rows"][-1] == [99], queried
        request = Request(f"{client.base_url}/api/db/query",
                          data=json.dumps({"db": "agent_state", "query": "DELETE FROM fixture_query_rows"}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            rejected = json.load(response)
            assert response.status == 400
        assert rejected["success"] is False and "read-only" in rejected["error"], rejected
        with closing(sqlite3.connect(state_db)) as db:
            assert db.execute("SELECT COUNT(*) FROM fixture_query_rows").fetchone()[0] == 101

        _, source = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "source", "root": str(root), "path": "alpha.py", "start_line": 3, "end_line": 4,
        }))
        assert source["success"] is True and "calculate" in source["text"], source
        for action in ("semantic", "intelligence"):
            _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
                "action": action, "root": str(root), "query": "calculate",
            }))
            assert result["success"] and result["fallback_used"], result
            assert result["degraded_reason"] == "serena_disabled", result
            assert "calculate" in json.dumps(result), result
        _, callers = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "callers", "root": str(root), "query": "calculate",
        }))
        assert callers["success"] is True and "invoke" in json.dumps(callers["callers"]), callers
        _, callees = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "callees", "root": str(root), "query": "invoke",
        }))
        assert callees["success"] is True and "calculate" in json.dumps(callees["callees"]), callees
        _, outline = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "ast_outline", "root": str(root), "path": "alpha.py",
        }))
        assert outline["success"] is True and "calculate" in json.dumps(outline), outline
        def repo_action(action, **arguments):
            _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
                "action": action, "root": str(root), **arguments,
            }))
            return result

        for action, arguments, expected in (
            ("map", {}, "alpha.py"),
            ("profile", {}, "Python"),
            ("investigate", {"query": "calculate"}, "calculate"),
            ("call_graph", {"query": "invoke"}, "calculate"),
            ("implementations", {"query": "Parent"}, "Child"),
            ("refactor_impact", {"path": "alpha.py", "query": "calculate"}, "gamma.py"),
            ("skeletonize", {"query": "def calculate(x):\n    return x + 1\n"}, "calculate"),
        ):
            result = repo_action(action, **arguments)
            assert result["success"] is True, (action, result)
            assert expected.lower() in json.dumps(result).lower(), (action, result)
            if action == "skeletonize":
                assert "return x + 1" not in result["skeleton_code"] and "..." in result["skeleton_code"], result
        renamed = repo_action("ast_refactor", path="alpha.py", old_symbol="calculate",
                              new_symbol="renamed_calculate", staged=False)
        assert renamed["success"] is True and "renamed_calculate" in json.dumps(renamed), renamed
        assert "def calculate" in (root / "alpha.py").read_text(encoding="utf-8")
        _, cycles = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "circular_dependencies", "root": str(root), "language": "python",
        }))
        assert cycles["success"] is True, cycles
        assert ["alpha", "beta", "alpha"] in [item["cycle"] for item in cycles["cycles"]], cycles
        _, complexity = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "complexity", "root": str(root), "path": "alpha.py",
        }))
        assert complexity["success"] is True and "calculate" in json.dumps(complexity), complexity
        _, mutants = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "mutation_test", "root": str(root), "path": "alpha.py",
        }))
        assert mutants["success"] is True and mutants["mutants_count"] > 0, mutants
        assert (root / "alpha.py").read_text(encoding="utf-8").endswith("return x + 1\n")
        status, matrix = _http_json(f"{client.base_url}/api/test_matrix?{urlencode({'root': str(root)})}")
        assert status == 200 and matrix["success"], matrix
        status, summary = _http_json(f"{client.base_url}/api/benchmark/summary")
        assert status == 200 and isinstance(summary, dict), summary
        status, timeline = _http_json(f"{client.base_url}/api/telemetry/timeline?limit=5")
        assert status == 200 and isinstance(timeline, dict), timeline
        _, state = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "repo_state", "root": str(root),
        }))
        assert state["success"] is True, state
        patch = "--- a/alpha.py\n+++ b/alpha.py\n@@ -1,4 +1,4 @@\n import beta\n \n def calculate(x):\n-    return x + 1\n+    return x + 2\n"
        _, validation = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "validate_patch", "root": str(root), "query": patch,
        }))
        assert validation["valid"] is True, validation
        assert "return x + 1" in (root / "alpha.py").read_text(encoding="utf-8")
        digest = hashlib.sha256((root / "alpha.py").read_bytes()).hexdigest()
        _, verified = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "verify", "root": str(root), "evidence": [
                {"path": "alpha.py", "file_sha256": digest},
                {"path": "alpha.py", "file_sha256": "0" * 64},
            ],
        }))
        assert verified["success"] and verified["stale_count"] == 1, verified
        assert [item["status"] for item in verified["checked"]] == ["current", "stale"], verified
        _, schema = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "schema_inspect", "root": str(root), "path": "fixture.sqlite",
        }))
        assert schema["success"] is True and "items" in schema["tables"], schema
        _, plan = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "explain_query", "root": str(root), "path": "fixture.sqlite",
            "query": "SELECT name FROM items WHERE name = 'Ada'",
        }))
        assert plan["success"] is True and plan["uses_index"] is True, plan
        _, topology = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "topology", "root": str(root),
        }))
        assert topology["success"] is True and topology["module_graph"]["edge_count"] >= 2, topology
        _, stubs = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "generate_types", "root": str(root), "path": "alpha.py",
        }))
        assert stubs["success"] is True and "calculate" in stubs["stub_content"], stubs
        _, audit = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "audit_dependencies", "root": str(root),
        }))
        assert audit["success"] is True and audit["total_dependencies"] == 1, audit
        assert audit["advisory_data_current"] is False, audit
        (root / "requirements.txt").write_text(
            "example-package==1.0.0\nsecond-package==2.0.0\n", encoding="utf-8"
        )
        _, updated = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "audit_dependencies", "root": str(root),
        }))
        assert updated["success"] is True and updated["total_dependencies"] == 2, updated
        url = client.base_url + "/api/audit_dependencies?" + urlencode({"root": str(root)})
        with urlopen(url, timeout=15) as response:
            get_audit = json.load(response)
        assert get_audit["success"] is True and get_audit["total_dependencies"] == 2
        with urlopen(f"{client.base_url}/api/repo/state?{urlencode({'root': str(root)})}", timeout=15) as response:
            get_state = json.load(response)
        assert get_state["success"] is True, get_state
        query_root = urlencode({"root": str(root), "path": "alpha.py"})
        with urlopen(f"{client.base_url}/api/code/ast_outline?{query_root}", timeout=15) as response:
            get_outline = json.load(response)
        assert get_outline["success"] and "calculate" in json.dumps(get_outline), get_outline
        (tmp_path / "outside.py").write_text("PRIVATE_FIXTURE_SENTINEL = 1\n", encoding="utf-8")
        for invalid_path in ("missing.py", "../outside.py"):
            status, rejected_outline = _http_json(
                f"{client.base_url}/api/code/ast_outline?{urlencode({'root': str(root), 'path': invalid_path})}"
            )
            assert status == (404 if invalid_path == "missing.py" else 403), rejected_outline
            assert rejected_outline["success"] is False and rejected_outline["terminal"] is True, rejected_outline
            assert "PRIVATE_FIXTURE_SENTINEL" not in json.dumps(rejected_outline)

        with urlopen(f"{client.base_url}/api/repo/topology?{query_root}", timeout=15) as response:
            get_topology = json.load(response)
        assert get_topology["success"] and get_topology["module_graph"]["edge_count"] >= 2, get_topology
        with urlopen(f"{client.base_url}/api/repo/dead_code?{query_root}", timeout=15) as response:
            get_dead = json.load(response)
        assert get_dead["success"] and get_dead["dead_code"], get_dead
        with urlopen(f"{client.base_url}/api/git/history_search?{urlencode({'root': str(root), 'query': 'Initial fixture'})}", timeout=15) as response:
            get_history = json.load(response)
        assert get_history["success"] and get_history["count"] == 1, get_history
        for endpoint, arguments, expected in (
            ("/api/code/symbol", {"symbol": "calculate"}, "calculate"),
            ("/api/code/find_symbol", {"pattern": "calculate"}, "calculate"),
            ("/api/code/symbols_overview", {"path": "alpha.py"}, "calculate"),
            ("/api/code/find_referencing_symbols", {"symbol": "calculate"}, "gamma.py"),
            ("/api/code/callees", {"symbol": "invoke"}, "calculate"),
            ("/api/code/ast_outline", {"path": "alpha.py"}, "calculate"),
        ):
            status, result = _http_json(client.base_url + endpoint,
                                        {"root": str(root), **arguments})
            assert status == 200 and result["success"], (endpoint, result)
            assert expected in json.dumps(result), (endpoint, result)
        status, invalid_callees = _http_json(client.base_url + "/api/code/callees",
                                               {"root": str(root), "symbol": "invoke", "limit": 0})
        assert status == 400 and invalid_callees["success"] is False, invalid_callees
        for endpoint in ("/api/code/find_implementations", "/api/code/implementations"):
            status, implementations = _http_json(client.base_url + endpoint,
                                                   {"root": str(root), "symbol": "Parent"})
            assert status == 200 and implementations["success"], (endpoint, implementations)
            assert "Child" in json.dumps(implementations["implementations"]), implementations
        status, declaration = _http_json(client.base_url + "/api/code/declaration",
                                         {"root": str(root), "symbol": "calculate"})
        assert status == 200 and declaration["success"], declaration
        assert declaration["declaration"]["name"] == "calculate", declaration
        status, missing_declaration = _http_json(client.base_url + "/api/code/declaration",
                                                 {"root": str(root), "symbol": "missing_fixture_symbol"})
        assert status == 404 and missing_declaration["error_code"] == "declaration_not_found", missing_declaration
        symbol_query = urlencode({"root": str(root), "symbol": "calculate"})
        status, git_state = _http_json(f"{client.base_url}/api/git/status?{urlencode({'root': str(root)})}")
        assert status == 200 and git_state["success"] and "requirements.txt" in json.dumps(git_state), git_state
        status, worktrees = _http_json(f"{client.base_url}/api/coord/worktrees?{urlencode({'root': str(root)})}")
        assert status == 200 and worktrees["success"] and len(worktrees["worktrees"]) == 1, worktrees
        for endpoint, params in (
            ("find_symbol", {"pattern": "calculate"}),
            ("symbol", {"symbol": "calculate"}),
            ("symbols_overview", {"path": "alpha.py"}),
            ("diagnostics", {"path": "alpha.py"}),
            ("find_implementations", {"symbol": "calculate"}),
        ):
            status, result = _http_json(f"{client.base_url}/api/code/{endpoint}?{urlencode({'root': str(root), **params})}")
            assert status == 200 and result["success"], (endpoint, result)
            if endpoint in {"find_symbol", "symbol", "symbols_overview"}:
                assert "calculate" in json.dumps(result), (endpoint, result)
        with urlopen(f"{client.base_url}/api/code/find_referencing_symbols?{symbol_query}", timeout=15) as response:
            get_references = json.load(response)
        assert get_references["success"] and "gamma.py" in json.dumps(get_references), get_references
        with urlopen(f"{client.base_url}/api/symbol_callgraph?{symbol_query}", timeout=15) as response:
            get_calls = json.load(response)
        assert get_calls["success"] and any(
            edge["from"] == "gamma:4" and edge["to"] == "calculate" for edge in get_calls["edges"]
        ), get_calls
        with urlopen(f"{client.base_url}/api/refactor_impact?{urlencode({'root': str(root), 'file': 'alpha.py', 'symbol': 'calculate'})}", timeout=15) as response:
            get_impact = json.load(response)
        assert get_impact["success"] and "gamma.py" in json.dumps(get_impact), get_impact
        with urlopen(f"{client.base_url}/api/resolve_imports?{urlencode({'root': str(root), 'symbols': 'calculate', 'language': 'python'})}", timeout=15) as response:
            get_imports = json.load(response)
        assert get_imports["success"] and "alpha" in json.dumps(get_imports), get_imports
        request = Request(
            f"{client.base_url}/api/repo/topology",
            data=json.dumps({"root": str(root)}).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urlopen(request, timeout=15) as response:
            post_topology = json.load(response)
        assert post_topology["success"] is True and post_topology["module_graph"]["edge_count"] >= 2
        _, environment = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "env_compat", "root": str(root),
        }))
        assert environment["success"] is True and "requirements.txt" in environment["dependencies"], environment
        _, dataset = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "generate_dataset", "root": str(root),
            "query": '{"name":"str","age":"int"}', "max_tokens": 3,
        }))
        assert dataset["success"] is True and dataset["count"] == 3, json.dumps(dataset)
        rows = json.loads(dataset["data"])
        assert len(rows) == 3 and rows[0] == {"name": "Name_1", "age": 10}
        _, invalid = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "generate_dataset", "root": str(root), "query": "not JSON",
        }))
        assert invalid["success"] is False, invalid
        profile = cProfile.Profile()
        profile.runcall(sum, range(100))
        profile.dump_stats(str(root / "fixture.pstats"))
        _, digest = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "profile_digest", "root": str(root), "path": "fixture.pstats",
        }))
        assert digest["success"] is True, digest
        _, dead = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "dead_code", "root": str(root), "limit": 10}))
        assert dead["success"] and dead["dead_code"], dead
        _, hotspots = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "hotspots", "root": str(root), "days": 365, "limit": 10}))
        assert hotspots["success"] and hotspots["hotspots"], hotspots
        _, types = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "type_stubs", "root": str(root), "path": "alpha.py"}))
        assert "calculate" in types["stub_content"], types
        _, impact = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "impact", "root": str(root)}))
        assert impact["success"], impact
        _, deterministic = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "deterministic", "root": str(root), "query": "calculate"}))
        assert deterministic["success"] and "calculate" in json.dumps(deterministic), deterministic
        _, diagnosis = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "diagnose", "root": str(root), "query": "calculate fails"}))
        assert diagnosis["success"] and diagnosis["error_type"] == "UnknownError", diagnosis
        _, briefing = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "briefing", "root": str(root)}))
        assert briefing["success"] and briefing["stack"] == ["Python"], briefing
        _, knowledge = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "knowledge_query", "root": str(root), "query": "calculate", "limit": 2}))
        assert knowledge["success"] is False and knowledge["status_code"] == 404, knowledge
        _, packages = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "package_audit", "root": str(root), "path": "requirements.txt"}))
        original_db = (root / "fixture.sqlite").read_bytes()
        _, migrations = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "migration_drift", "root": str(root), "path": "fixture.sqlite"}))
        _, rules = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "synthesize_rules", "root": str(root)}))
        _, split = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "split_changes", "root": str(root), "changed_paths": ["requirements.txt"]}))
        assert packages["success"] and packages["resolved_count"] == 2, packages
        assert packages["status"] == "unknown" and packages["warnings"], packages
        assert migrations["success"] is False and migrations["status"] == "schema_source_unavailable", migrations
        migrations_dir = root / "migrations"
        migrations_dir.mkdir()
        (migrations_dir / "001.sql").write_text(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, description TEXT);", encoding="utf-8"
        )
        _, drift = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "migration_drift", "root": str(root), "path": "fixture.sqlite",
        }))
        assert drift["success"] and drift["drift_detected"], drift
        assert drift["column_drifts"][0]["missing_in_db"] == ["description"], drift
        assert (root / "fixture.sqlite").read_bytes() == original_db
        assert rules["success"] and rules["rule_count"] >= 2, rules
        assert split["cluster_count"] == 1 and split["clusters"][0]["files"] == ["requirements.txt"], split
        _, history = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "git_history_search", "root": str(root), "query": "Initial fixture",
        }))
        assert history["success"] and history["count"] == 1, history
        _, graph = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "cross_project_graph", "root": str(root), "project_roots": [str(root)],
        }))
        assert graph["success"], graph
        _, symbols = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "cross_project_symbols", "root": str(root), "query": "calculate",
        }))
        assert symbols["success"] and "calculate" in json.dumps(symbols), symbols
        _, cross_impact = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "cross_project_impact", "root": str(root), "query": "calculate",
        }))
        assert cross_impact["success"], cross_impact
        _, patched = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "patch", "root": str(root), "path": "alpha.py",
            "old_code": "return x + 1", "new_code": "return x + 2",
        }))
        assert patched["success"], patched
        assert "return x + 2" in (root / "alpha.py").read_text(encoding="utf-8")
        _, reverted = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "revert", "root": str(root), "path": "alpha.py",
        }))
        assert reverted["success"], reverted
        assert "return x + 1" in (root / "alpha.py").read_text(encoding="utf-8")
        (root / "routes.py").write_text(
            "@app.get('/api/items')\ndef items(): return []\n", encoding="utf-8"
        )
        frontend = root / "frontend"
        frontend.mkdir()
        (frontend / "client.js").write_text(
            "fetch('/api/items');\nfetch('/api/missing');\n", encoding="utf-8"
        )
        for action, arguments, expected in (
            ("dependency_slice", {"query": "calculate", "path": "alpha.py"}, "calculate"),
            ("package_audit", {"path": "requirements.txt"}, "requirements.txt"),
            ("api_spec", {}, "/api/items"),
            ("reachability_dead_code", {"path": "gamma.py"}, "gamma"),
        ):
            _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
                "action": action, "root": str(root), **arguments,
            }))
            assert result["success"] and expected in json.dumps(result), (action, result)
        _, invariants = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "code_invariants", "root": str(root), "path": "alpha.py",
        }))
        assert invariants["success"] and invariants["complete"] and invariants["files_checked"] == 1, invariants
        _, contract = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "cross_repo_contract", "root": str(root), "path": str(frontend),
        }))
        assert contract["success"] and contract["matched_contracts_count"] == 1, contract
        assert contract["unmatched_frontend_calls"] == ["/api/missing"], contract
        _, files = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "find_files", "root": str(root), "pattern": "alpha.py",
        }))
        assert files["success"] and "alpha.py" in json.dumps(files), files
        _, info = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "file_info", "root": str(root), "path": "alpha.py",
        }))
        assert info["success"] and "alpha.py" in json.dumps(info), info
        _, structure = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "structural_search", "root": str(root), "query": "fn:calculate",
        }))
        assert structure["success"] and "alpha.py" in json.dumps(structure["matches"]), structure
        (root / "fixture_secret.py").write_text(
            "AWS_SECRET = " + repr("AKIA" + "IOSFODNN7EXAMPLE") + "\n", encoding="utf-8"
        )
        _, scan = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "secret_scan", "root": str(root), "path": "fixture_secret.py",
        }))
        assert scan["success"] and scan["leak_count"] >= 1, scan
        assert "AKIA" + "IOSFODNN7EXAMPLE" not in json.dumps(scan), scan
        audit = repo_action("security_audit")
        assert audit["success"] is True and "AKIA" + "IOSFODNN7EXAMPLE" not in json.dumps(audit), audit
        reachability = repo_action("reachability_dead_code", path="gamma.py", limit=10)
        assert reachability["success"] is True and reachability["complete"] is True, reachability
        assert reachability["entrypoints"] == ["gamma.py"] and reachability["dead_code_count"] > 0, reachability
        (root / "api_fixture.py").write_text(
            'from fastapi import FastAPI\napp = FastAPI()\n@app.get("/items")\ndef items():\n    return []\n',
            encoding="utf-8",
        )
        spec = repo_action("api_spec")
        assert spec["success"] is True, spec
        assert any(row["path"] == "/items" and row["method"] == "GET" for row in spec["endpoints"]), spec
        first_page = repo_action("api_spec", limit=1)
        assert first_page["success"] and first_page["next_offset"] == 1, first_page
        next_page = repo_action("api_spec", limit=1, offset=1, expected_revision=first_page["inventory_revision"])
        assert next_page["success"] and next_page["inventory_revision"] == first_page["inventory_revision"], next_page
        assert {row["path"] for row in first_page["endpoints"] + next_page["endpoints"]} == {"/items", "/api/items"}

        imports = repo_action("resolve_imports", query="calculate")
        assert imports["success"] is True and "calculate" in json.dumps(imports), imports
        (root / "tests").mkdir(exist_ok=True)
        (root / "tests" / "test_alpha.py").write_text(
            "from alpha import calculate\n\ndef test_calculate(): assert calculate(1) == 2\n", encoding="utf-8"
        )
        matrix = repo_action("test_matrix", changed_paths=["tests/test_alpha.py"])
        assert matrix["success"] is True and "test_alpha.py" in json.dumps(matrix), matrix
        (root / "task.py").write_text("def task(): return True\n", encoding="utf-8")
        (root / "contest.py").write_text("def contest(): return True\n", encoding="utf-8")
        (root / "special.py").write_text("def special(): return True\n", encoding="utf-8")
        (root / "tests" / "test_task.py").write_text("def test_exact_name_match(): assert True\n", encoding="utf-8")
        (root / "tests" / "test_task_scheduler.py").write_text("def test_scheduler_only(): assert True\n", encoding="utf-8")
        indexed = app.code_index.update_files_batch(
            str(root), [
                "task.py", "contest.py", "special.py",
                "tests/test_task.py", "tests/test_task_scheduler.py",
            ]
        )
        assert indexed["success"] is True, indexed
        impact = app.deterministic.affected_tests(
            str(root), changed_paths=["task.py", "contest.py", "special.py"]
        )
        assert impact["success"] is True, impact
        suggested = set(impact["test_files"])
        assert "tests/test_task.py" in suggested, impact
        assert "tests/test_task_scheduler.py" not in suggested, impact
        assert "contest.py" not in suggested and "special.py" not in suggested, impact
        diff = "--- a/alpha.py\n+++ b/alpha.py\n@@ -3,1 +3,1 @@\n-    return x + 1\n+    return x + 2\n"
        graph_diff = repo_action("call_graph_diff", diff=diff)
        assert graph_diff["success"] is True, graph_diff
        status, symbols = _http_json(client.base_url + "/api/symbol_callgraph", {
            "root": str(root), "symbol": "calculate",
        })
        assert status == 200 and symbols["success"] and "calculate" in json.dumps(symbols), symbols

        config_url = f"{client.base_url}/api/project/config"
        status, initial = _http_json(f"{config_url}?{urlencode({'root': str(root)})}")
        assert status == 200 and initial["success"], initial
        change = {"root": str(root), "confirmed": True, "expected_revision": initial["config_revision"],
                  "patch": {"model_profile": "high"}}
        status, saved = _http_json(config_url, change)
        assert status == 200 and saved["success"], saved
        status, effective = _http_json(f"{config_url}?{urlencode({'root': str(root)})}")
        assert status == 200 and effective["settings"]["model_profile"] == "high", effective
        assert effective["config_revision"] != initial["config_revision"]
        status, conflict = _http_json(config_url, change)
        assert status == 409 and conflict["error_code"] == "revision_conflict", conflict
        expected_posts = {
            "/api/repo/schema_inspect", "/api/repo/explain_query",
            "/api/repo/env_compat", "/api/repo/circular_dependencies",
            "/api/repo/generate_types", "/api/repo/complexity",
            "/api/repo/mutation_test", "/api/repo/generate_dataset",
            "/api/repo/diagnose",
            "/api/repo/briefing",
            "/api/repo/deterministic",
            "/api/repo/impact",
            "/api/repo/synthesize_rules",
            "/api/repo/state",
            "/api/repo/code_invariants",
            "/api/repo/profile_digest",
            "/api/repo/callers",
            "/api/repo/find_files",
            "/api/repo/dead_code",
            "/api/repo/secret_scan",
            "/api/repo/migration_drift",
            "/api/repo/package_audit",
            "/api/repo/file_info",
            "/api/repo/hotspots",
            "/api/repo/cross_repo_contract",
            "/api/repo/type_stubs",
        }
        expected_posts.update({
            "/api/cross_project_graph", "/api/cross_project_symbols", "/api/cross_project_impact",
            "/api/repo/knowledge/query", "/api/repo/patch", "/api/repo/revert",
            "/api/audit_dependencies", "/api/code/ast_outline",
        })
        expected_posts.update({
            "/api/repo/map", "/api/repo/profile", "/api/repo/investigate",
            "/api/repo/call_graph", "/api/refactor_impact", "/api/repo/skeletonize",
            "/api/repo/reachability_dead_code", "/api/repo/api_spec",
            "/api/resolve_imports", "/api/test_matrix", "/api/repo/call_graph_diff",
            "/api/repo/dependency_slice", "/api/security_audit", "/api/symbol_callgraph",
        })
        assert expected_posts <= seen_posts, expected_posts - seen_posts
    finally:
        if client is not None:
            client.close()
        if thread is not None:
            server.shutdown()
            thread.join(timeout=3)
        server.server_close()
        if app is not None:
            app.close()


def test_dependency_audit_rejects_unavailable_manifest_index():
    engine = SimpleNamespace(refresh_manifests=lambda _root: {"success": False, "reason": "manifest_source_unverified"})
    result = ServiceCoordinationMixin.audit_dependencies(SimpleNamespace(deterministic=engine), "fixture")
    assert result["success"] is False
    assert result["error_code"] == "dependency_manifest_index_unavailable"
    assert result["manifest_refresh"]["reason"] == "manifest_source_unverified"
