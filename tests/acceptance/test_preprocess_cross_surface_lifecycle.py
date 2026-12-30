"""Temporary-project lifecycle through HTTP, MCP stdio and the desktop bridge."""

import asyncio
from contextlib import closing
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from tests.test_http_route_operation_acceptance import running_http_hub


def test_project_lifecycle_agrees_across_http_mcp_and_desktop(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    root = tmp_path / "project"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "orders.py").write_text("def paid():\n    return True\n", encoding="utf-8")
    other = tmp_path / "other-project"
    other.mkdir()
    (other / "inventory.py").write_text("def available():\n    return 1\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "pre-state"), "auto_start_ollama": False},
        "features": {"rag": False}, "ollama": {"enabled": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "require_project_markers": False, "fs_watcher_enabled": True, "watcher_refresh_seconds": 1,
                          "disable_llm_card_synthesis": True, "idle_diagnostics_enabled": False,
                          "hot_queries_enabled": False},
    }
    tools = RepositoryTools(config)
    deterministic = DeterministicEngine(config, tools)
    services = SimpleNamespace(repo_profile=lambda _: {}, repo_map=lambda *_: {})
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    pre = ProjectPreprocessor(config, services, SimpleNamespace(index_reset=False, workspace_id=str),
                              scheduler, SimpleNamespace(), tools, deterministic=deterministic)
    pre.enabled = True
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
    monkeypatch.setattr(pre, "_yield", lambda: False)
    monkeypatch.setattr(pre, "_gpu_yield", lambda: False)
    monkeypatch.setattr(app, "preprocessor", pre)
    monkeypatch.setattr(app.services, "preprocessor", pre)
    client_config = tmp_path / "client.toml"
    client_config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[server]\n'
        f'port={urlsplit(base).port}\nauto_start_ollama=false\n'
        f'state_dir={json.dumps(str(tmp_path / "client-state"))}\n'
        '[hardware]\nprofile="cpu"\nauto_tune=false\n[ollama]\nenabled=false\n'
        '[llama_cpp]\nmode="off"\n[setup]\ninstall_optional_tools=false\n',
        encoding="utf-8",
    )
    repo = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("LOCAL_AI_", "GIT_"))}
    env.update(LOCAL_AI_CONFIG=str(client_config), PYTHONDONTWRITEBYTECODE="1")
    bootstrap = ("import sys; sys.path.insert(0,sys.argv[1]); import local_ai_hub.mcp_server as s; "
                 "s.CLIENT.auto_start=False; s._ACCOUNTING_REPORTER.record=lambda event:None; s.main()")
    params = StdioServerParameters(command=sys.executable,
                                   args=["-B", "-c", bootstrap, str(repo / "src")],
                                   cwd=str(tmp_path), env=env)

    def post(action, target=root):
        req = Request(base + "/api/preprocess",
                      data=json.dumps({"action": action, "root": str(target)}).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(req, timeout=15) as response:
            result = json.load(response)
        assert result["success"], result

    def wait_for(predicate, message):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        raise AssertionError(message)

    def finish(target=root):
        deadline = time.monotonic() + 30
        stable_generation = None
        stable_since = None
        stable_interval = max(1.0, float(config["preprocessing"]["watcher_refresh_seconds"]) + 0.1)
        for _ in range(1000):
            row = dict(pre._project_row(str(target)))
            if (row["status"] == "complete"
                    and row["inventory_completed_generation"] >= row["inventory_request_generation"]):
                generation = row["inventory_request_generation"]
                if generation != stable_generation:
                    stable_generation = generation
                    stable_since = time.monotonic()
                elif stable_since is not None and time.monotonic() - stable_since >= stable_interval:
                    return
                time.sleep(0.05)
                continue
            stable_generation = None
            stable_since = None
            if time.monotonic() >= deadline:
                break
            if not pre._step(row):
                # Watcher notifications can invalidate a selected checkpoint.
                # Read the durable row again before attempting the next step.
                time.sleep(0.05)
        raise AssertionError(f"Preprocessing did not complete: {row}")

    async def exercise():
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()

            async def compare_once(*, registered=True):
                with urlopen(base + "/api/preprocess/projects?page=1&offset=0&limit=100", timeout=15) as response:
                    http = json.load(response)
                tool = await session.call_tool("local_ai_repo", {
                    "action": "preprocess_status", "mode": "all_projects", "limit": 20,
                })
                assert not tool.isError, tool
                mcp = tool.structuredContent
                bridge = subprocess.run(
                    [sys.executable, "-B", str(repo / "tools/desktop.py"), "--bridge", "--config", str(client_config)],
                    input=json.dumps({"op": "read", "args": {"view": "Projects"}}),
                    capture_output=True, text=True, timeout=40, check=True,
                )
                envelope = json.loads(bridge.stdout)
                assert envelope["ok"], envelope
                desktop = envelope["result"]
                expected = {str(other)} | ({str(root)} if registered else set())
                for result in (http, mcp, desktop):
                    assert {p["root"] for p in result["projects"]} == expected
                other_rows = [next(p for p in result["projects"] if p["root"] == str(other))
                              for result in (http, mcp, desktop)]
                def lifecycle_state(row):
                    return tuple(row.get(key) for key in ("status", "phase", "paused", "error_code", "recovery_action"))

                if any(lifecycle_state(p) != lifecycle_state(other_rows[0]) for p in other_rows):
                    return None
                if not registered:
                    return other_rows[0]
                rows = [next(p for p in result["projects"] if p["root"] == str(root))
                        for result in (http, mcp, desktop)]
                if len({(row["root"], lifecycle_state(row)) for row in rows}) != 1:
                    return None
                return rows[0]

            async def compare(*, registered=True):
                # Status projections can briefly differ while watcher attachment
                # requests inventory. Require convergence after bounded settling.
                for delay in (0, 0.3, 1, 2, 4):
                    if delay:
                        await asyncio.sleep(delay)
                    result = await compare_once(registered=registered)
                    if result is not None:
                        return result
                raise AssertionError("HTTP, MCP and desktop projections did not converge")

            post("register")
            watcher.start()
            wait_for(lambda: pre._watcher_covers(str(root)), "filesystem watcher did not attach")
            finish()
            post("register", other)
            wait_for(lambda: pre._watcher_covers(str(other)), "second project watcher did not attach")
            finish(other)
            await compare()
            # Drain notifications delivered during the initial bridge read.
            # No background worker runs in this fixture.
            finish(other)
            baseline = pre._project_row(str(other))["inventory_request_generation"]
            post("pause")
            assert (await compare())["paused"] is True
            unaffected = pre._project_row(str(other))
            assert unaffected["inventory_request_generation"] == baseline
            assert unaffected["status"] == "complete"
            wait_for(lambda: not pre._watcher_covers(str(root)), "filesystem watcher did not detach")
            post("resume")
            wait_for(lambda: pre._watcher_covers(str(root)), "filesystem watcher did not reattach")
            finish()
            assert (await compare())["status"] == "complete"
            (root / "src").rename(tmp_path / "outside")
            # Windows may report descendant deletions instead of a directory
            # move. Both paths must queue reconciliation.
            wait_for(lambda: pre._project_row(str(root))["status"] != "complete",
                     "filesystem watcher did not queue the moved directory")
            finish()
            await compare()
            with closing(pre._connect()) as con:
                assert con.execute("SELECT COUNT(*) FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == 0
            with closing(deterministic._connect()) as con:
                assert con.execute("SELECT COUNT(*) FROM files WHERE root=?", (str(root),)).fetchone()[0] == 0
            (root / "src").mkdir()
            source = root / "src" / "orders.py"
            source.write_text("def settled():\n    return True\n", encoding="utf-8")
            wait_for(lambda: pre._project_row(str(root))["status"] != "complete",
                     "filesystem watcher did not queue recreation")
            finish()
            await compare()

            def stored_hash():
                with closing(pre._connect()) as con:
                    row = con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path=?",
                                      (str(root), "src/orders.py")).fetchone()
                    return row[0] if row else None

            original_hash = stored_hash()
            assert original_hash is not None
            source.write_text("def settled():\n    return False\n", encoding="utf-8")
            wait_for(lambda: pre._project_row(str(root))["status"] != "complete",
                     "filesystem watcher did not queue edit")
            finish()
            assert stored_hash() != original_hash
            await compare()
            source.unlink()
            wait_for(lambda: pre._project_row(str(root))["status"] != "complete",
                     "filesystem watcher did not queue deletion")
            finish()
            assert stored_hash() is None
            await compare()
            post("refresh")
            finish()
            await compare()
            post("cancel")
            await compare()
            wait_for(lambda: not pre._watcher_covers(str(root)), "filesystem watcher did not detach after cancel")
            # Simulate a durable interrupted write in the temporary registry.
            # Every surface must advise inspection instead of automatic replay.
            # _set_project intentionally preserves an existing pause status.
            # Seed the durable error state directly in this isolated registry.
            with closing(pre._connect()) as con:
                con.execute("UPDATE projects SET status='error',paused=1,retry_after=0,last_error=? WHERE root=?",
                            ("checkpoint_outcome_unknown", str(root)))
                con.commit()
            interrupted = await compare()
            assert interrupted["error_code"] == "checkpoint_outcome_unknown"
            assert interrupted["recovery_action"] == "inspect_unknown_outcome"
            post("unregister")
            assert (await compare(registered=False))["status"] == "complete"
            with closing(pre._connect()) as con:
                assert con.execute("SELECT COUNT(*) FROM file_refs WHERE root=?", (str(other),)).fetchone()[0] == 1
            post("unregister", other)

    watcher = threading.Thread(target=pre._fs_watcher_loop, daemon=True)
    try:
        asyncio.run(exercise())
    finally:
        pre._stop.set()
        if watcher.ident is not None:
            watcher.join(timeout=5)
        pre.close()
        deterministic.close()
