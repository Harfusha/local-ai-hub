import time
from types import SimpleNamespace

from local_ai_hub import preprocess_controls, preprocess_status
from local_ai_hub.preprocess import ProjectPreprocessor


def test_slot_hint_reuses_probes_only_within_observation_window(monkeypatch, tmp_path):
    root = str(tmp_path / "checkout")
    probes = []
    available = True
    monkeypatch.setattr(preprocess_status, "project_directory_available",
                        lambda path: probes.append(path) or available)
    monkeypatch.setattr(preprocess_status, "_metadata_only_worktree_alias", lambda _path: False)
    preprocess_controls._slot_checkout_available.cache_clear()
    try:
        assert preprocess_controls._slot_checkout_available(root, 1)
        available = False
        assert preprocess_controls._slot_checkout_available(root, 1)
        assert not preprocess_controls._slot_checkout_available(root, 2)
        assert probes == [root, root]
    finally:
        preprocess_controls._slot_checkout_available.cache_clear()


def test_selected_step_rechecks_metadata_only_checkout(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "main.py").write_text("value = 1\n", encoding="utf-8")
    prep = ProjectPreprocessor(
        {"server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
         "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}},
        None, SimpleNamespace(workspace_id=lambda _root: "fixture"),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False), None, None,
    )
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        row = dict(prep._project_row(str(root)))
        monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
        monkeypatch.setattr(preprocess_status, "_metadata_only_worktree_alias", lambda _root: True)
        monkeypatch.setattr(prep, "_step_inventory", lambda _row: (_ for _ in ()).throw(AssertionError("ran")))
        before = time.time()
        assert prep._step(row) is False
        current = prep._project_row(str(root))
        assert current["status"] == "waiting" and current["retry_after"] >= before
    finally:
        prep.close()
