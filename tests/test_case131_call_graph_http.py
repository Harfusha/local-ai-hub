"""CASE131 qualified Python caller evidence over the actual loopback routes."""
import json
import threading
from urllib.request import Request, urlopen

from local_ai_hub import http_server
from local_ai_hub.app import LocalAIApp


def test_case131_qualified_caller_and_coverage_over_http(tmp_path, monkeypatch):
    root = tmp_path / "alpha"
    target = "src/demo_core/paths.py"
    consumer = "src/demo_core/consumer.py"
    symbol = "demo_core.paths::normalize_path"
    files = {
        "src/demo_core/__init__.py": "",
        target: "def normalize_path(value):\n    return value.strip()\n",
        consumer: ("from demo_core.paths import normalize_path\n\n"
                   "def load_project(value):\n    return normalize_path(value)\n"),
    }
    for path, source in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(source, encoding="utf-8")

    with http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler) as server:
        port = server.server_address[1]
        config = tmp_path / "fixture.toml"
        config.write_text(
            '[local_ai_hub]\nconfig_schema_version=1\n'
            f'[server]\nbind="127.0.0.1"\nport={port}\n'
            f'state_dir={json.dumps(str(tmp_path / "state"))}\nauto_start_ollama=false\n'
            '[ollama]\nenabled=false\n[smart_ollama]\nenabled=false\n'
            '[background_gpu]\nenabled=false\n[preprocessing]\nenabled=false\n'
            '[code_intelligence]\nenabled=false\nserena_enabled=false\n'
            '[prewarm]\nenabled=false\n[setup]\ninstall_optional_tools=false\n'
            '[models]\nallow_hf_downloads=false\n'
            f'[security]\nallowed_roots={json.dumps([str(root)])}\n', encoding="utf-8",
        )

        def post(route, **fields):
            payload = {"root": str(root), "symbol": symbol, **fields}
            request = Request(f"http://127.0.0.1:{port}{route}", data=json.dumps(payload).encode(),
                              headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=15) as response:
                assert response.status == 200
                return json.load(response)

        app = LocalAIApp(str(config))
        try:
            monkeypatch.setattr(http_server, "APP", app)
            indexed = app.code_index.update_files_batch(str(root), list(files))
            assert indexed["success"], indexed
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                impact = post("/api/refactor_impact", file=target)
                graph = post("/api/repo/call_graph", depth=1, limit=5)
            finally:
                server.shutdown()
                thread.join(timeout=3)
        finally:
            app.close()

    for result in (impact, graph):
        assert result["success"] and result.get("index_available") is not False, result
        assert result["request_id"], result
    assert impact["target_file"] == target
    assert impact["symbols_analyzed"] == [symbol]
    assert impact["coverage"]["complete"] is False
    # Standard HTTP may omit diagnostic fields. Absence cannot establish freshness.
    assert impact.get("freshness", {}).get("status") in {None, "not_checked"}
    assert impact["risk_level"] == "UNKNOWN"
    assert consumer in impact["impacted_files"]
    assert graph["symbol"] == symbol and graph["depth"] == 1
    assert graph["coverage"]["complete"] is False
    assert graph["coverage"]["callers"]["complete"] is False
    assert graph["callers"][0]["resolution"] == "import_candidate"
    if (graph.get("freshness", {}).get("status") in {None, "not_checked", "not_reported", "mixed"}
            or graph["truncated"] or graph["stale"] or not graph["coverage"]["complete"]):
        assert graph["partial"] is True, graph
    if graph["coverage"]["complete"]:
        assert not graph["truncated"] and not graph["subquery_errors"]
        assert all(graph["coverage"][side]["complete"] for side in ("callers", "callees"))

    for result, key, count in ((impact, "caller_symbol", "callers_count"), (graph, "caller", "caller_count")):
        assert result[count] == len(result["callers"])
        sites = {(row["path"], row["line"], row[key].split("::")[-1])
                 for row in result["callers"] if row["kind"] == "calls"}
        assert sites == {(consumer, 4, "load_project")}, json.dumps(result)


def test_qualified_callers_use_same_root_file_and_module_before_paging(tmp_path):
    from local_ai_hub.code_index import CodeIndex
    from local_ai_hub.repo_tools import RepositoryTools

    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    root = tmp_path / "project"
    other = tmp_path / "other"

    def seed(folder, bindings):
        folder.mkdir()
        for filename, module in bindings.items():
            (folder / filename).write_text(
                f"from {module} import normalize_path\n"
                "def load_project(value):\n    return normalize_path(value)\n", encoding="utf-8",
            )
        assert index.update_files_batch(str(folder), list(bindings))["success"]

    seed(root, {"a.py": "unrelated.paths", "b.py": "demo_core.paths", "c.py": "demo_core.paths"})
    seed(other, {"a.py": "demo_core.paths"})
    symbol = "demo_core.paths::normalize_path"
    first = index.find_callers(str(root), symbol, limit=1)
    assert first["has_more"] and first["next_offset"] == 1
    last = index.find_callers(str(root), symbol, limit=1, offset=first["next_offset"])
    assert not last["has_more"]
    assert [row["path"] for row in first["callers"] + last["callers"]] == ["b.py", "c.py"]
    assert all(not page["coverage"]["complete"] for page in (first, last))
    assert index.find_callers(str(root), "absent.paths::normalize_path")["callers"] == []
    assert index.find_callers(str(root), "normalize_path")["count"] == 3
