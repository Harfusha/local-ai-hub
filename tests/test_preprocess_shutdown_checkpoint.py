import threading
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor


def test_shutdown_keeps_checkpoint_resources_until_worker_exits(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False},
    }
    prep = ProjectPreprocessor(
        config, None, SimpleNamespace(workspace_id=lambda _: "fixture"),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False), None, None,
    )
    release = threading.Event()
    worker = threading.Thread(target=release.wait, daemon=True)
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        prep._set_project(str(root), status="running", phase="hash")
        worker.start()
        prep._cpu_thread = worker
        prep.request_shutdown()
        assert prep._stop.is_set()
        assert prep._project_row(str(root))["status"] == "running"
        assert prep.close(timeout=0.01) is False
        assert prep._project_row(str(root))["status"] == "running"
        release.set()
        worker.join(timeout=2)
        assert prep.close(timeout=2) is True
        assert prep._project_row(str(root))["status"] == "queued"
        assert prep.close(timeout=0) is True
    finally:
        release.set()
        if worker.is_alive():
            worker.join(timeout=2)
        prep.close(timeout=2)
