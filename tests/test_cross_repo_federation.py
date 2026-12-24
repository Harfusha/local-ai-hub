from __future__ import annotations

from tests.code_index_relation_fixtures import RelationFixtureConnection

from contextlib import closing
from pathlib import Path
import sqlite3
import pytest
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.code_index import CodeIndex


def test_cross_repo_symbol_find_and_impact(tmp_path: Path):
    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(cfg, repo_tools=None)
    engine = DeterministicEngine(cfg, repo_tools=None, code_index=index)

    repo_backend = str(tmp_path / "backend")
    repo_frontend = str(tmp_path / "frontend")

    # Seed symbols and refs into code_index
    # Backend defines UserAuthenticationService and AuthenticateUser
    with index._lock, closing(RelationFixtureConnection(index._connect())) as con:
        con.execute(
            "INSERT INTO symbols (root, path, name, kind, line, end_line, name_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (repo_backend, "services/auth.py", "UserAuthenticationService", "class", 10, 50, "UserAuthenticationService"),
        )
        con.execute(
            "INSERT INTO symbols (root, path, name, kind, line, end_line, name_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (repo_backend, "services/auth.py", "AuthenticateUser", "function", 20, 35, "AuthenticateUser"),
        )
        # Frontend references AuthenticateUser
        con.execute(
            "INSERT INTO refs (root, path, name, line, kind) VALUES (?, ?, ?, ?, ?)",
            (repo_frontend, "src/api/authClient.ts", "AuthenticateUser", 15, "call"),
        )
        con.execute(
            "INSERT INTO refs (root, path, name, line, kind) VALUES (?, ?, ?, ?, ?)",
            (repo_frontend, "src/views/Login.vue", "AuthenticateUser", 42, "call"),
        )
        con.commit()

    # 1. Test cross_repo_symbol_find
    find_res = engine.cross_repo_symbol_find([repo_backend, repo_frontend], "AuthenticateUser")
    assert find_res["success"] is True
    assert find_res["total"] >= 1
    assert any(s["name"] == "AuthenticateUser" and s["repo"] == repo_backend for s in find_res["symbols"])

    # 2. Test cross_project_impact
    impact_res = engine.cross_project_impact("AuthenticateUser", [repo_backend, repo_frontend])
    assert impact_res["success"] is True
    assert impact_res["symbol"] == "AuthenticateUser"
    assert impact_res["origin_repo"] == repo_backend
    assert repo_frontend in impact_res["impacted_repos"]
    assert impact_res["cross_boundary_references_count"] == 2
    assert impact_res["risk_score"] in ("medium", "high", "critical")
    assert impact_res["suggested_order_of_edits"] == [repo_backend, repo_frontend]


def test_cross_project_graph_coalesces_shared_route_edges(tmp_path: Path):
    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    engine = DeterministicEngine(cfg, repo_tools=None)
    repo_backend = str(tmp_path / "backend")
    repo_frontend = str(tmp_path / "frontend")

    with engine._lock, closing(engine._connect()) as con:
        con.executemany(
            "INSERT INTO facts(root, path, kind, name, value, line) VALUES (?, ?, 'route', '', ?, 1)",
            [
                (repo_backend, "api.py", "/users"),
                (repo_backend, "api.py", "/health"),
                (repo_frontend, "client.ts", "/users"),
                (repo_frontend, "client.ts", "/health"),
            ],
        )
        con.commit()

    result = engine.cross_project_graph([repo_backend, repo_frontend, repo_backend])
    route_edges = [edge for edge in result["edges"] if edge["type"] == "shared_route"]
    assert len(route_edges) == 1
    assert set(route_edges[0]["labels"]) == {"/users", "/health"}
    assert result["projects"] == 2


def _seed_graph_metadata(con, root: str) -> None:
    con.execute("INSERT INTO project_state(root,manifest_hash,generation,updated_at) VALUES (?, 'fixture-manifest', 7, 123)", (root,))
    con.execute("INSERT INTO files(root,path,content_hash,language,is_test,updated_at) VALUES (?, 'code.py', 'fixture-hash', 'python', 0, 123)", (root,))


def test_cross_project_graph_reports_exact_caps_and_positive_file_evidence(tmp_path: Path):
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}}, repo_tools=None)
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    with engine._lock, closing(engine._connect()) as con:
        for root, overflow in [(a, 0), (b, 1)]:
            _seed_graph_metadata(con, root)
            con.executemany("INSERT INTO dependencies(root,source,name) VALUES (?, 'z-manifest.json', ?)",
                            [(root, f"pkg-{i:04d}") for i in reversed(range(500 + overflow))])
            con.execute("INSERT INTO dependencies(root,source,name) VALUES (?, 'a-manifest.json', 'pkg-0000')", (root,))
            con.executemany("INSERT INTO facts(root,path,kind,name,value,line) VALUES (?, 'z-route.py', 'route', '', ?, 2)",
                            [(root, f"/r-{i:04d}") for i in reversed(range(200 + overflow))])
            con.execute("INSERT INTO facts(root,path,kind,name,value,line) VALUES (?, 'a-route.py', 'route', '', '/r-0000', 5)", (root,))
            con.executemany("INSERT INTO facts(root,path,kind,name,value,line) VALUES (?, 'entry.py', 'entrypoint_file', '', ?, 1)",
                            [(root, f"entry-{i:04d}.py") for i in reversed(range(20 + overflow))])
        con.commit()
        # Index triggers advance generation and timestamp as evidence is written.
        expected_metadata = con.execute("SELECT generation,updated_at FROM project_state WHERE root=?", (a,)).fetchone()
    result = engine.cross_project_graph([a, b, a])
    assert result["projects"] == 2
    assert result["shared_packages"] == 500 and result["shared_routes"] == 200
    assert result["nodes"][1]["packages"] == [f"pkg-{i:04d}" for i in range(500)]
    assert result["nodes"][1]["routes"] == [f"/r-{i:04d}" for i in range(200)]
    assert result["nodes"][1]["entrypoints"] == [f"entry-{i:04d}.py" for i in range(20)]
    coverage = result["coverage"]
    assert coverage["source_current"] is None and not coverage["observation_complete"]
    assert not coverage["read_complete"]
    by_root = {item["root"]: item for item in coverage["roots"]}
    assert by_root[a]["indexed_file_rows"] == 1 and by_root[a]["manifest_scan_recorded"] is True
    assert (by_root[a]["generation"], by_root[a]["index_updated_at"]) == tuple(expected_metadata)
    assert by_root[a]["index_state"] == "recorded" and by_root[a]["read_complete"] is True
    assert by_root[b]["read_state"] == "observed" and not by_root[b]["read_complete"]
    for field in ("packages", "routes", "entrypoints"):
        assert by_root[a]["collections"][field]["truncated"] is False
        assert by_root[b]["collections"][field]["truncated"] is True
    assert {"root": a, "type": "shared_package", "label": "pkg-0000", "path": "a-manifest.json"} in result["evidence"]
    assert {"root": b, "type": "shared_route", "label": "/r-0000", "path": "a-route.py"} in result["evidence"]
    assert len(result["evidence"]) == 2 * (500 + 200)


def test_cross_project_graph_empty_index_and_read_failure_do_not_certify_absence(tmp_path: Path, monkeypatch):
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}}, repo_tools=None)
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    with engine._lock, closing(engine._connect()) as con:
        for root in (a, b):
            con.execute("INSERT INTO dependencies(root,source,name) VALUES (?, 'manifest.json', 'shared')", (root,))
        con.execute("INSERT INTO facts(root,path,kind,name,value,line) VALUES (?, 'api.py', 'route', '', '/same', 1)", (a,))
        con.commit()
    initial = engine.cross_project_graph([a, b])
    assert initial["coverage"]["read_complete"] is True
    assert initial["coverage"]["observation_complete"] is False
    assert all(item["index_state"] == "unrecorded" for item in initial["coverage"]["roots"])
    assert initial["shared_packages"] == 1
    original_connect = engine._connect

    class FaultyRead:
        def __init__(self):
            self.connection = original_connect()
        def execute(self, sql, args=()):
            if "kind='route'" in sql and args[0] == b:
                raise sqlite3.OperationalError("synthetic route query failure")
            return self.connection.execute(sql, args)
        @property
        def in_transaction(self):
            return self.connection.in_transaction
        def close(self):
            self.connection.close()

    monkeypatch.setattr(engine, "_connect", FaultyRead)
    result = engine.cross_project_graph([a, b])
    assert result["shared_packages"] == 1 and result["shared_routes"] == 0
    faulty = result["coverage"]["roots"][1]
    assert faulty["read_state"] == "partial"
    assert faulty["collections"]["routes"]["truncated"] is None
    assert faulty["collections"]["routes"]["returned"] is None
    assert {"stage": "routes", "error_class": "OperationalError"} in faulty["errors"]
    assert not result["coverage"]["read_complete"] and not result["coverage"]["observation_complete"]

    def no_connection():
        raise sqlite3.OperationalError("synthetic open failure")

    monkeypatch.setattr(engine, "_connect", no_connection)
    unavailable = engine.cross_project_graph([a, b])
    assert unavailable["coverage"]["snapshot_started"] is False
    assert unavailable["coverage"]["source_current"] is None
    assert unavailable["evidence"] == []
    assert all(item["read_state"] == "unavailable" and item["indexed_file_rows"] is None
               and item["errors"] == [{"stage": "snapshot", "error_class": "OperationalError"}]
               for item in unavailable["coverage"]["roots"])


def test_cross_project_graph_reads_all_roots_in_one_snapshot(tmp_path: Path, monkeypatch):
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}}, repo_tools=None)
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    with engine._lock, closing(engine._connect()) as con:
        for root in (a, b):
            _seed_graph_metadata(con, root)
        con.execute("INSERT INTO facts(root,path,kind,name,value,line) VALUES (?, 'api.py', 'route', '', '/late', 1)", (a,))
        con.commit()
    original_connect = engine._connect
    observations = {"connections": 0, "written": False}

    class SnapshotProbe:
        def __init__(self):
            observations["connections"] += 1
            self.connection = original_connect()
        def execute(self, sql, args=()):
            result = self.connection.execute(sql, args)
            if "kind='route'" in sql and args[0] == a and not observations["written"]:
                assert self.connection.in_transaction
                observations["written"] = True
                with closing(original_connect()) as writer:
                    writer.execute("INSERT INTO facts(root,path,kind,name,value,line) VALUES (?, 'late.py', 'route', '', '/late', 1)", (b,))
                    writer.commit()
            return result
        @property
        def in_transaction(self):
            return self.connection.in_transaction
        def close(self):
            self.connection.close()

    monkeypatch.setattr(engine, "_connect", SnapshotProbe)
    first = engine.cross_project_graph([a, b])
    assert observations == {"connections": 1, "written": True}
    assert first["shared_routes"] == 0 and first["coverage"]["observation_complete"] is True
    monkeypatch.setattr(engine, "_connect", original_connect)
    second = engine.cross_project_graph([a, b])
    assert second["shared_routes"] == 1 and second["coverage"]["source_current"] is None


def test_cross_project_graph_uses_actual_parser_route_names_not_http_methods(tmp_path: Path):
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}}, repo_tools=None)
    a, b = [tmp_path / name for name in ("a", "b")]
    for root in (a, b):
        root.mkdir()
        (root / "api.py").write_text(
            "from fastapi import FastAPI\napp = FastAPI()\n"
            + f"@app.get('/only-{root.name}')\ndef private(): return {{}}\n",
            encoding="utf-8",
        )
        assert engine.update_file(str(root), "api.py")["success"] is True
        assert engine.refresh_manifests(str(root))["success"] is True
    roots = [str(a.resolve()), str(b.resolve())]
    distinct = engine.cross_project_graph(roots)
    assert distinct["shared_routes"] == 0 and not distinct["edges"]
    for root, method in ((a, "get"), (b, "post")):
        with (root / "api.py").open("a", encoding="utf-8") as source:
            source.write(f"@app.{method}('/shared')\ndef shared(): return {{}}\n")
        assert engine.update_file(str(root), "api.py")["success"] is True
    (b / "z.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n@app.get('/shared')\ndef duplicate(): return {}\n", encoding="utf-8")
    assert engine.update_file(str(b), "z.py")["success"] is True
    graph = engine.cross_project_graph(roots)
    assert graph["shared_routes"] == 1
    assert graph["nodes"][0]["routes"] == ["/only-a", "/shared"]
    assert graph["nodes"][1]["routes"] == ["/only-b", "/shared"]
    assert [edge["label"] for edge in graph["edges"] if edge["type"] == "shared_route"] == ["/shared"]
    assert {row["root"]: (row["path"], row["method"]) for row in graph["evidence"] if row["type"] == "shared_route"} == {
        roots[0]: ("api.py", "GET"), roots[1]: ("api.py", "POST")}
    assert graph["coverage"]["observation_complete"] is True
    assert graph["coverage"]["route_semantics"] == "literal_path_only"
    from local_ai_hub.agent_diagnostics import project_agent_response
    # HTTP projects ordinary responses twice; public graph coverage must survive both.
    wire = project_agent_response(project_agent_response(graph, enabled=False), enabled=False)
    assert all(row["recorded_index_state"] == "recorded" and "index_state" not in row
               and isinstance(row["index_updated_at"], (int, float)) for row in wire["coverage"]["roots"])
    assert all(row["index_state"] == row["recorded_index_state"] == "recorded" for row in graph["coverage"]["roots"])
    assert project_agent_response({"success": True, "index_state": "private"}, enabled=False) == {"success": True}
    with engine._lock, closing(engine._connect()) as con:
        con.executemany("INSERT INTO facts(root,path,kind,name,value,line) VALUES (?, 'legacy.py', 'route', '', ?, 1)",
                        [(root, value) for root in roots for value in ("/legacy-shared", "GET", "")])
        con.commit()
    graph = engine.cross_project_graph(roots)
    assert graph["shared_routes"] == 2
    assert all("GET" not in node["routes"] and "" not in node["routes"] for node in graph["nodes"])
    assert not graph["coverage"]["observation_complete"]
    for item in graph["coverage"]["roots"]:
        assert item["collections"]["routes"]["legacy_path_fallback_labels"] == 1
        assert item["collections"]["routes"]["ignored_invalid_rows"] == 2
    legacy = [row for row in graph["evidence"] if row["label"] == "/legacy-shared"]
    assert len(legacy) == 2 and all("method" not in row for row in legacy)
