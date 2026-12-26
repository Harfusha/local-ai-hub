"""Isolated HTTP and desktop bridge acceptance for registered summaries."""
import json
import asyncio
import os
import subprocess
import sys
import threading
from pathlib import Path

from local_ai_hub import http_server, mcp_server
from local_ai_hub.app import LocalAIApp
from local_ai_hub.client import HubClient


def test_registered_summaries_through_http_and_desktop_bridge(tmp_path, monkeypatch):
    repo = Path(__file__).resolve().parents[1]
    roots = [tmp_path / "a", tmp_path / "b"]
    for root in roots:
        root.mkdir()
    plans = roots[0] / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    (plans / "plan_fixture.plan.json").write_text(json.dumps({
        "schema_version": 1, "id": "plan_fixture", "title": "Fixture",
        "lifecycle": "active", "tasks": {}, "description": "PRIVATE-SECRET",
    }), encoding="utf-8")
    for index in range(25):
        plan_id = f"plan_extra_{index:02}"
        (plans / f"{plan_id}.plan.json").write_text(json.dumps({
            "schema_version": 1, "id": plan_id, "title": plan_id, "lifecycle": "active", "tasks": {},
        }), encoding="utf-8")
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    config = tmp_path / "isolated.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n[server]\n"
        + f"port = {server.server_address[1]}\nstate_dir = {json.dumps(str(tmp_path / 'state'))}\n"
        + "auto_start_ollama = false\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false\n"
        + "[observability]\nenabled = false\n[background_gpu]\nenabled = false\n"
        + "[preprocessing]\nenabled = false\n[agent_state]\nenabled = true\n"
        + "[code_intelligence]\nenabled = false\nserena_enabled = false\npreprocess_serena = false\n"
        + "[setup]\ninstall_optional_tools = false\ninstall_dir = " + json.dumps(str(tmp_path / "installation"))
        + "\n[prewarm]\nenabled = false\n[models]\nallow_hf_downloads = false\n"
        + "[security]\nallowed_roots = " + json.dumps([str(tmp_path)]) + "\n",
        encoding="utf-8",
    )
    app = None
    thread = None
    try:
        app = LocalAIApp(str(config))
        monkeypatch.setattr(http_server, "APP", app)
        con = app.preprocessor._connect()
        try:
            for root in roots:
                con.execute("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                            "VALUES(?,?,'queued','inventory',1,1)", (str(root), str(root)))
            con.commit()
        finally:
            con.close()
        con = app.work_orchestrator._connect()
        try:
            con.execute("INSERT INTO work_orders VALUES(?,?,?,?,?,?,0,1,2)",
                        ("work-fixture", str(roots[1]), "PRIVATE-SECRET", "queued", "{}", "{}"))
            con.commit()
        finally:
            con.close()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = {**os.environ, "LOCAL_AI_CONFIG": str(config)}

        def call(op, args):
            result = subprocess.run([sys.executable, "-B", str(repo / "tools/desktop.py"),
                                     "--bridge", "--config", str(config)],
                                    input=json.dumps({"op": op, "args": args}), capture_output=True,
                                    text=True, encoding="utf-8", timeout=40, env=env, cwd=repo, check=True)
            payload = json.loads(result.stdout)
            assert payload["ok"], payload
            return payload["result"]

        catalog = call("plan_catalog", {"root_offset": 0})
        assert catalog["registered_count"] == 2
        assert catalog["next_root_offset"] == 0 and catalog["next_plan_offset"] == 25
        continuation = {"root_offset": 0, "registry_revision": catalog["registry_revision"],
                        "plan_offset": 25, "plan_revision": catalog["next_plan_revision"]}
        remainder = call("plan_catalog", continuation)
        ids = [p["id"] for page in (catalog, remainder) for row in page["projects"] for p in row["plans"]]
        assert len(ids) == len(set(ids)) == 26 and "plan_fixture" in ids
        assert remainder["next_root_offset"] is None
        operations = call("registered_operations", {"kind": "work_orders", "offset": 0, "limit": 50})
        assert [(row["root"], row["work_id"]) for row in operations["items"]] == [(str(roots[1]), "work-fixture")]
        assert "PRIVATE-SECRET" not in json.dumps([catalog, operations])
        client = HubClient(config_path=str(config), auto_start=False)
        try:
            monkeypatch.setattr(mcp_server, "CLIENT", client)
            monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)
            for arguments, expected in (
                ({"action": "plan_catalog"}, catalog),
                ({"action": "plan_catalog", "offset": 0, "state_revision": continuation["registry_revision"],
                  "plan_offset": 25, "plan_revision": continuation["plan_revision"]}, remainder),
                ({"action": "operations_inventory", "kind": "work_orders"}, operations),
            ):
                _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", arguments))
                assert result["success"], result
                assert (result.get("projects") == expected.get("projects") if "projects" in expected
                        else result.get("items") == expected.get("items")), result
        finally:
            client.close()
    finally:
        if thread is not None:
            server.shutdown()
            thread.join(timeout=3)
        server.server_close()
        if app is not None:
            app.close()
