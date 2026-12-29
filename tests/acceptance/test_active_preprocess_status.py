"""Status remains responsive during a real, isolated preprocessing step."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from urllib.request import Request, urlopen

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from tests.test_http_route_operation_acceptance import running_http_hub


def test_status_observes_active_project_step(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    repo = Path(__file__).resolve().parents[2]
    assert not tmp_path.resolve().is_relative_to(repo)
    root = tmp_path / "project"
    root.mkdir()
    (root / "orders.py").write_text("def paid():\n    return True\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "features": {"rag": False},
        "ollama": {"enabled": False},
        "preprocessing": {
            "enabled": False, "reject_temp_projects": False, "require_project_markers": False,
            "fs_watcher_enabled": False, "disable_llm_card_synthesis": True,
            "idle_diagnostics_enabled": False, "hot_queries_enabled": False,
        },
    }
    tools = RepositoryTools(config)
    services = SimpleNamespace(repo_profile=lambda _: {}, repo_map=lambda *_: {})
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    pre = ProjectPreprocessor(
        config, services, SimpleNamespace(index_reset=False, workspace_id=str),
        scheduler, SimpleNamespace(), tools, deterministic=DeterministicEngine(config, tools),
    )
    pre.enabled = True
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
    monkeypatch.setattr(pre, "_yield", lambda: False)
    monkeypatch.setattr(pre, "_gpu_yield", lambda: False)
    monkeypatch.setattr(app, "preprocessor", pre)
    monkeypatch.setattr(app.services, "preprocessor", pre)

    request = Request(base + "/api/preprocess", data=json.dumps(
        {"action": "register", "root": str(root)}
    ).encode(), headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=10) as response:
        result = json.load(response)
    assert result["success"], result
    row = dict(pre._project_row(str(root)))
    assert row["phase"] == "inventory"
    entered, release = threading.Event(), threading.Event()
    inventory = pre._step_inventory

    def held_inventory(row):
        entered.set()
        if not release.wait(20):
            raise TimeoutError("status reader did not release inventory")
        return inventory(row)

    monkeypatch.setattr(pre, "_step_inventory", held_inventory)

    def status():
        start = time.monotonic()
        with urlopen(base + "/api/preprocess/projects?page=1&offset=0&limit=100", timeout=5) as response:
            result = json.load(response)
        assert time.monotonic() - start < 5
        return result

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(pre._run_project_step, row)
        try:
            assert entered.wait(10), "inventory step did not start"
            active = status()
            project = next(p for p in active["projects"] if p["root"] == str(root))
            assert project["step_activity"]["state"] == "executing"
            assert project["step_activity"]["phase"] == "inventory"
            assert active["activity_snapshot"]["executing_projects"] == 1

            def live_status():
                with urlopen(base + "/api/live/status?light=1", timeout=5) as response:
                    return json.load(response)

            # Seed the live HTTP snapshot while the inventory step is owned.
            seeded = live_status()
            assert seeded["preprocessing"]["activity_snapshot"]["executing_projects"] == 1
            with app._live_status_lock:
                key, = [k for k in app._live_status_cache if k.startswith("light:process:")]
                stamp, data = app._live_status_cache[key]
                app._live_status_cache[key] = (time.monotonic() - 6, data)
                refresh_lock = app._live_status_refresh_locks[key]
            with refresh_lock:
                stale = live_status()
            assert stale["snapshot_cached"] is True
            assert stale["snapshot_stale"] is True
            assert stale["status_age_ms"] >= 6000
            assert stale["preprocessing"]["stale"] is True
            assert stale["preprocessing"]["activity_snapshot"]["executing_projects"] == 1
            refreshed = live_status()
            assert not refreshed.get("snapshot_stale")
            assert not refreshed["preprocessing"].get("stale")
            assert refreshed["preprocessing"]["activity_snapshot"]["executing_projects"] == 1
        finally:
            release.set()
        future.result(timeout=15)

    after = status()
    project = next(p for p in after["projects"] if p["root"] == str(root))
    assert project["step_activity"]["state"] == "idle"
    assert after["activity_snapshot"]["executing_projects"] == 0
    # Previous response remains a point-in-time snapshot after the step ends.
    assert active["activity_snapshot"]["executing_projects"] == 1
