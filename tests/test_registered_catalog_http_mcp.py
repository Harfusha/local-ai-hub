"""Read-only registered catalogs through the real loopback client and MCP dispatch."""

import asyncio
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from tests.test_http_route_operation_acceptance import running_http_hub


def test_registered_catalogs_reach_mcp_without_exposing_unregistered_data(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    root = tmp_path / "registered"
    root.mkdir()
    second = tmp_path / "registered-z"
    second.mkdir()
    plans = root / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    (plans / "plan_a.plan.json").write_text(json.dumps({
        "schema_version": 1, "id": "plan_a", "title": "Fixture", "lifecycle": "active",
        "tasks": {"task_a": {"private": "PRIVATE-SENTINEL"}},
    }), encoding="utf-8")
    registry = tmp_path / "registry.sqlite"
    with closing(sqlite3.connect(registry)) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
        con.execute("INSERT INTO projects VALUES (?,?)", (str(root.resolve()), time.time()))
        con.execute("INSERT INTO projects VALUES (?,?)", (str(second.resolve()), time.time()))
        con.commit()
    store = tmp_path / "swarm.sqlite"
    with closing(sqlite3.connect(store)) as con:
        con.execute("CREATE TABLE agent_swarms(swarm_id TEXT PRIMARY KEY, root TEXT, state TEXT, "
                    "receipt_id TEXT, created_at REAL, updated_at REAL)")
        con.executemany("INSERT INTO agent_swarms VALUES (?,?,?,?,?,?)", [
            ("swarm-a", str(root.resolve()), "running", None, 1., 2.),
            ("swarm-foreign", str(tmp_path / "unregistered"), "running", None, 1., 2.),
        ])
        con.executescript("""
            CREATE TABLE work_orders(work_id TEXT, root TEXT, state TEXT, created_at REAL,
                updated_at REAL, cancel_requested INTEGER, payload_json TEXT, result_json TEXT);
            CREATE TABLE async_jobs(job_id TEXT, action TEXT, state TEXT, created_at REAL,
                updated_at REAL, attempts INTEGER, cancel_requested INTEGER, task_id TEXT,
                error TEXT, payload_json TEXT);
            CREATE TABLE async_job_progress(job_id TEXT, attempt INTEGER, progress_percent REAL);
        """)
        con.execute("INSERT INTO work_orders VALUES (?,?,?,?,?,?,?,?)", (
            "work-a", str(root.resolve()), "running", 1., 2., 0, '{"task_id":"task-a","prompt":"PRIVATE-SENTINEL"}',
            "{}",
        ))
        con.execute("INSERT INTO async_jobs VALUES (?,?,?,?,?,?,?,?,?,?)", (
            "job-a", "review", "running", 1., 2., 1, 0, "task-a", "",
            json.dumps({"root": str(root.resolve()), "prompt": "PRIVATE-SENTINEL"}),
        ))
        con.execute("INSERT INTO async_job_progress VALUES (?,?,?)", ("job-a", 1, 42.))
        con.commit()
    endpoint = urlsplit(base_url)
    config = tmp_path / "mcp-client.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[server]\n'
        f'port={endpoint.port}\nauto_start_ollama=false\nstate_dir={json.dumps((tmp_path / "client-state").as_posix())}\n'
        '[hardware]\nprofile="cpu"\nauto_tune=false\n[ollama]\nenabled=false\n[llama_cpp]\nmode="off"\n'
        '[features]\ncoord=true\n[setup]\ninstall_optional_tools=false\n', encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("LOCAL_AI_", "GIT_"))}
    env.update(LOCAL_AI_CONFIG=str(config), PYTHONDONTWRITEBYTECODE="1")
    bootstrap = ("import sys; sys.path.insert(0,sys.argv[1]); import local_ai_hub.mcp_server as s; "
                 "s.CLIENT.auto_start=False; s._ACCOUNTING_REPORTER.record=lambda event:None; s.main()")
    params = StdioServerParameters(command=sys.executable,
        args=["-B", "-c", bootstrap, str(Path(__file__).resolve().parents[1] / "src")],
        cwd=str(tmp_path), env=env)
    with (patch.object(app.preprocessor, "_read_connection", side_effect=lambda **kw: sqlite3.connect(registry)),
          patch.object(app, "swarm", SimpleNamespace(db_path=store)),
          patch.object(app, "work_orchestrator", SimpleNamespace(path=store)),
          patch.object(app, "async_jobs", SimpleNamespace(path=store)),
          patch.dict(app.config, {"features": {"coord": True}})):
        async def exercise():
            async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                async def call(action, **arguments):
                    result = await session.call_tool("local_ai_coord", {"action": action, **arguments})
                    assert not result.isError and isinstance(result.structuredContent, dict)
                    return result.structuredContent

                catalog = await call("plan_catalog")
                inventory = await call("operations_inventory", kind="swarms")
                registry_revision = inventory["scope"]["registry_revision"]
                first_scope = await call("operations_inventory", kind="swarms", scope_end=1,
                                         registry_revision=registry_revision)
                next_scope = await call("operations_inventory", kind="swarms", scope_offset=1,
                                        registry_revision=registry_revision)
                assert first_scope["scope"]["next_offset"] == 1
                assert next_scope["scope"]["next_offset"] is None and next_scope["items"] == []
                work = await call("operations_inventory", kind="work_orders")
                jobs = await call("operations_inventory", kind="async_jobs")
                page = await call("plan_catalog", limit=1)
                assert page["next_root_offset"] == 1 and page["registry_revision"]
                with closing(sqlite3.connect(registry)) as con:
                    con.execute("UPDATE projects SET registered_at=registered_at+1 WHERE root=?", (str(second.resolve()),))
                    con.commit()
                changed = await call("plan_catalog", offset=1, state_revision=page["registry_revision"])
                return catalog, inventory, work, jobs, changed

        catalog, inventory, work, jobs, changed = asyncio.run(exercise())
        assert catalog["success"], catalog.get("error")
        assert catalog["projects"][0]["plans"][0]["id"] == "plan_a"
        assert inventory["success"] and [row["swarm_id"] for row in inventory["items"]] == ["swarm-a"]
        assert work["success"], work
        assert work["items"][0]["work_id"] == "work-a"
        assert jobs["success"] and jobs["items"][0]["job_id"] == "job-a"
        assert not changed["success"] and changed["error_code"] == "catalog_changed"
        assert "PRIVATE-SENTINEL" not in json.dumps(catalog)
        assert "PRIVATE-SENTINEL" not in json.dumps([work, jobs])
        assert "swarm-foreign" not in json.dumps(inventory)
