"""Exercise explicit command approval through the HTTP work-order route."""
import json
from contextlib import closing
from urllib import request

from local_ai_hub.work_orchestrator import WorkOrchestrator
from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_work_orchestrator import FakeArtifacts, FakeLeases, FakeServices, config, init_repo, wait_terminal


def test_http_work_order_runs_only_explicit_commands(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    root = init_repo(tmp_path)

    class Services(FakeServices):
        def __init__(self):
            super().__init__("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
            self.commands_run = []

        def command(self, args, *, request_cancel_event=None):
            if args.get("action") == "run":
                self.commands_run.append(args["command"])
            return super().command(args, request_cancel_event=request_cancel_event)

    services = Services()
    cfg = {**config(tmp_path), "models": {"fast_code": "fixture-model"}}
    work = WorkOrchestrator(cfg, tmp_path / "work-state", services, None, FakeLeases(), FakeArtifacts())

    def submit(commands, root):
        body = {"action": "submit", "root": str(root), "task": "change old to new",
                "mode": "bounded", "budget": {"max_steps": 8, "max_seconds": 60, "max_commands": 1}, "approved_commands": commands}
        req = request.Request(base_url + "/api/work-orders", data=json.dumps(body).encode(),
                              headers={"Content-Type": "application/json"})
        try:
            response = request.urlopen(req, timeout=15)
        except Exception as exc:
            if hasattr(exc, "read"):
                raise AssertionError(exc.read().decode()) from exc
            raise
        with response:
            result = json.load(response)
        assert result["success"], result
        result = wait_terminal(work, result["work_id"], timeout=30)
        assert result["status"] == "needs_agent", json.dumps(result, indent=2)
        return result

    try:
        with monkeypatch.context() as patch:
            patch.setattr(app, "work_orchestrator", work)
            patch.setitem(app.config, "features", {**app.config.get("features", {}), "tasks": True, "local_models": True, "work_orchestrator": True, "bounded_local_work": True})
            patch.setitem(app.config, "models", {"fast_code": "fixture-model"})
            submit([], root)
            assert services.commands_run == []
            services.delegate_calls = 0
            second = tmp_path / "second"
            second.mkdir()
            submit(["git diff --check"], init_repo(second))
            assert services.commands_run == ["git diff --check"]
    finally:
        work.close()


def test_mcp_work_order_management_roundtrip(running_http_hub, tmp_path, monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.client import HubClient
    from local_ai_hub.features import FeatureSet
    import asyncio
    from urllib.parse import urlsplit

    base_url, app = running_http_hub
    root = init_repo(tmp_path)
    cfg = {**config(tmp_path), "models": {"fast_code": "fixture-model"}}
    work = WorkOrchestrator(cfg, tmp_path / "work-state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(work, "_ensure_workers", lambda: None)
    monkeypatch.setattr(app, "work_orchestrator", work)
    monkeypatch.setitem(app.config, "features", {**app.config.get("features", {}),
                                                "tasks": True, "local_models": True,
                                                "work_orchestrator": True, "bounded_local_work": True})
    monkeypatch.setitem(app.config, "models", {"fast_code": "fixture-model"})
    monkeypatch.delitem(app.config, "_execution_manifest", raising=False)
    client_config = tmp_path / "client.toml"
    client_config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[server]\n'
        + f'port={urlsplit(base_url).port}\nstate_dir={json.dumps((tmp_path / "client-state").as_posix())}\n',
        encoding="utf-8",
    )
    client = HubClient(config_path=str(client_config), auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    client_cfg = {**cfg, "features": {"bounded_local_work": True},
                  "work_orchestrator": {"enabled": True}}
    monkeypatch.setattr(mcp_server, "CFG", client_cfg)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(client_cfg))

    async def call(action, work_id=""):
        from mcp.shared.memory import create_connected_server_and_client_session

        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            arguments = {"action": action, "root": str(root)}
            if action == "submit":
                arguments.update(task="Inspect the fixture", mode="bounded",
                                 budget={"max_steps": 8, "max_seconds": 60})
            else:
                arguments.update(work_id=work_id, timeout_seconds=1)
            response = await session.call_tool("local_ai_work", arguments)
            assert not response.isError
            return response.structuredContent

    try:
        submitted = asyncio.run(call("submit"))
        assert submitted["success"], json.dumps(submitted, ensure_ascii=False)
        work_id = submitted["work_id"]
        status = asyncio.run(call("status", work_id))
        assert status["success"] and status["status"] == "queued", status
        detail = asyncio.run(call("get", work_id))
        assert detail["success"] and detail["work_id"] == work_id, detail
        cancelled = asyncio.run(call("cancel", work_id))
        assert cancelled["success"] and cancelled["status"] == "cancelled", cancelled
        waited = asyncio.run(call("wait", work_id))
        assert waited["success"] is False and waited["status"] == "cancelled", waited
        assert waited["work_id"] == work_id
    finally:
        client.close()
        work.close()


def test_work_tool_advertises_only_supported_submit_mode():
    from local_ai_hub.generator import generate_mcp_tool_schemas

    config = {"features": {"bounded_local_work": True}, "work_orchestrator": {"enabled": True},
              "models": {"fast_code": "fixture-model"}}
    schema = generate_mcp_tool_schemas(config)["local_ai_work"]["parameters"]
    assert schema["properties"]["mode"]["enum"] == ["bounded"]


def test_work_tool_forwards_explicit_commands_without_extra_dispatch(tmp_path, monkeypatch, mcp_diagnostics_enabled):
    import asyncio
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet

    config = {"features": {"bounded_local_work": True}, "work_orchestrator": {"enabled": True},
              "models": {"fast_code": "fixture-model"}}
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(config))
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return {"success": True, "work_id": "wo_fixture"}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_work", {
        "action": "submit", "root": str(tmp_path), "task": "Review the parser",
        "approved_commands": ["git diff --check"],
    }))
    assert result[1]["success"] is True
    calls = [(path, payload) for path, payload in calls if path == "/api/work-orders"]
    assert len(calls) == 1
    assert calls[0][0] == "/api/work-orders"
    assert calls[0][1]["mode"] == "bounded"
    assert calls[0][1]["approved_commands"] == ["git diff --check"]


def test_disabled_work_keeps_existing_orders_manageable(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    cfg = {**config(tmp_path), "models": {"fast_code": "fixture-model"}}
    work = WorkOrchestrator(cfg, tmp_path / "work-state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(work, "_ensure_workers", lambda: None)
    root = init_repo(tmp_path)
    try:
        submitted = work.submit({"root": str(root), "task": "inspect", "mode": "bounded",
                                 "budget": {"max_steps": 8, "max_seconds": 60}})
        assert submitted["success"]
        work_id = submitted["work_id"]
        handoff = work.submit({"root": str(root), "task": "prepare", "mode": "bounded",
                               "budget": {"max_steps": 8, "max_seconds": 60}})
        assert handoff["success"]
        with closing(work._connect()) as con:
            con.execute("UPDATE work_orders SET state=?,result_json=? WHERE work_id=?",
                        ("needs_agent", json.dumps({"changed_files": ["a.txt"], "handoff_id": "fixture"}),
                         handoff["work_id"]))
        with monkeypatch.context() as patch:
            patch.setattr(app, "work_orchestrator", work)
            patch.setattr(work, "enabled", False)
            patch.setitem(app.config, "features", {**app.config.get("features", {}), "work_orchestrator": False})

            def post(action):
                req = request.Request(base_url + "/api/work-orders",
                                      data=json.dumps({"action": action, "work_id": work_id}).encode(),
                                      headers={"Content-Type": "application/json"})
                try:
                    response = request.urlopen(req, timeout=15)
                except Exception as exc:
                    if hasattr(exc, "read"):
                        raise AssertionError(exc.read().decode()) from exc
                    raise
                with response:
                    return json.load(response)

            assert post("status")["status"] == "queued"
            assert post("cancel")["status"] == "cancelled"
            assert post("status")["status"] == "cancelled"
            work_id = handoff["work_id"]
            assert post("cancel")["status"] == "cancelled"
            retained = json.loads(work._row(work_id)["result_json"])
            assert retained["changed_files"] == ["a.txt"]
            assert retained["cancellation"]["workspace_changes"] == "retained"
    finally:
        work.close()


def test_disabled_work_tool_exposes_only_existing_order_controls(monkeypatch, mcp_diagnostics_enabled):
    import asyncio
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.generator import generate_mcp_tool_schemas

    config = {"features": {"work_orchestrator": False}}
    features = FeatureSet(config)
    schema = generate_mcp_tool_schemas(config)["local_ai_work"]["parameters"]
    assert set(schema["properties"]["action"]["enum"]) == {"status", "wait", "get", "cancel"}
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return {"success": True, "status": "cancelled"}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_work", {"action": "cancel", "work_id": "wo_fixture"}))
    assert result[1]["success"]
    assert len([p for p, _ in calls if p == "/api/work-orders"]) == 1
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_work", {"action": "submit", "root": "C:/fixture", "task": "test", "mode": "bounded"}))
    assert not result[1]["success"]
    assert len([p for p, _ in calls if p == "/api/work-orders"]) == 1


def test_work_wait_respects_server_and_transport_limits(monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_tools_work import local_ai_work

    calls = []
    monkeypatch.setattr(mcp_server, "_timeout", lambda kind: 2.0 if kind == "quick" else 600.0)
    monkeypatch.setattr(mcp_server.CLIENT, "max_request_timeout", 10.0)
    def post(path, payload, *, timeout):
        calls.append((path, payload, timeout))
        return {"success": True, "work_id": "wo_fixture"}
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    local_ai_work("wait", work_id="wo_fixture", timeout_seconds=120)
    assert calls[-1][1]["timeout_seconds"] == 8.0
    assert calls[-1][2] == 10.0
    monkeypatch.setattr(mcp_server.CLIENT, "max_request_timeout", 1000.0)
    local_ai_work("wait", work_id="wo_fixture", timeout_seconds=120)
    assert calls[-1][1]["timeout_seconds"] == 90.0
    assert calls[-1][2] == 92.0
    local_ai_work("wait", work_id="wo_fixture", timeout_seconds=0)
    assert calls[-1][1]["timeout_seconds"] == 0.0
    assert calls[-1][2] == 2.0

    monkeypatch.setattr(mcp_server, "_timeout", lambda kind: 180.0)
    monkeypatch.setattr(mcp_server.CLIENT, "max_request_timeout", 10.0)
    local_ai_work("wait", work_id="wo_fixture", timeout_seconds=90)
    assert calls[-1][1]["timeout_seconds"] == 5.0
    assert calls[-1][2] == 10.0


def test_work_without_commands_or_coordination_uses_internal_fence(tmp_path):
    from local_ai_hub.features import FeatureSet

    cfg = config(tmp_path)
    cfg["features"] = {"bounded_local_work": True, "commands": False, "coord": False}
    cfg["models"] = {"fast_code": "fixture-model"}
    features = FeatureSet(cfg)
    assert features.operation_enabled("local_ai_work", "submit")
    root = init_repo(tmp_path)

    class Services(FakeServices):
        def command(self, *args, **kwargs):
            raise AssertionError("disabled commands must not be dispatched")

    services = Services("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    work = WorkOrchestrator(cfg, tmp_path / "work-state", services, None, FakeLeases(), FakeArtifacts())
    try:
        base = {"root": str(root), "task": "change old to new", "mode": "bounded",
                "budget": {"max_steps": 8, "max_seconds": 60}}
        rejected = work.submit({**base, "approved_commands": ["git diff --check"]})
        assert not rejected["success"] and "disabled" in rejected["error"]
        rejected = work.submit({**base, "task_id": "task_fixture"})
        assert not rejected["success"] and "disabled" in rejected["error"]
        submitted = work.submit(base)
        assert submitted["success"], submitted
        result = wait_terminal(work, submitted["work_id"], timeout=30)
        assert result["status"] == "needs_agent", result
        assert result["validation"]["state"] == "not_run"
        assert (root / "a.txt").read_text(encoding="utf-8").strip() == "new"
    finally:
        work.close()
