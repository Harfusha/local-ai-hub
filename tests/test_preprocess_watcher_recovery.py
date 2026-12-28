import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("event", ["lost", "attach", "directory"])
def test_failed_request_invalidates_coverage_until_reconciled(tmp_path, monkeypatch, event):
    root = tmp_path / "repo"
    root.mkdir()
    root = str(root.resolve())
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    prep.register(root)
    prep._background_work_allowed = lambda: True
    original = prep.request_project_inventory
    calls = []
    coverage = []

    def request(path, *, content_recheck=False):
        calls.append((path, content_recheck))
        if event == "attach" or len(calls) == 1:
            return False
        return original(path, content_recheck=content_recheck)

    monkeypatch.setattr(prep, "request_project_inventory", request)

    class Handler:
        pass

    class Observer:
        def start(self):
            pass

        def schedule(self, handler, path, recursive):
            prep._stop.set()
            prep._watcher_active = True
            prep._watched_roots = frozenset({root})
            coverage.append(prep._watcher_covers(root))
            if event == "lost":
                handler.on_events_lost(SimpleNamespace(src_path=path))
                coverage.append(prep._watcher_covers(root))
            elif event == "directory":
                handler.on_any_event(SimpleNamespace(event_type="moved", is_directory=True,
                                                     src_path=str(root) + "/old", dest_path=str(root) + "/new"))
                coverage.append(prep._watcher_covers(root))
            return object()

        def unschedule(self, watch):
            pass

        def stop(self):
            pass

        def join(self, timeout=None):
            pass

        def is_alive(self):
            return False

    watchdog = ModuleType("watchdog")
    watchdog.__path__ = []
    events = ModuleType("watchdog.events")
    events.FileSystemEventHandler = Handler
    observers = ModuleType("watchdog.observers")
    observers.Observer = Observer
    monkeypatch.setitem(sys.modules, "watchdog", watchdog)
    monkeypatch.setitem(sys.modules, "watchdog.events", events)
    monkeypatch.setitem(sys.modules, "watchdog.observers", observers)
    try:
        prep._fs_watcher_loop()
        assert len(calls) >= 2
        if event in {"lost", "directory"}:
            assert coverage == [True, False]
            assert not prep._missed_watch_events
            assert all(recheck for _, recheck in calls)
            row = prep._project_row(root)
            assert row["inventory_request_generation"] > 0
            assert row["inventory_content_recheck_generation"] == row["inventory_request_generation"]
        else:
            assert coverage == [True]
            assert prep._missed_watch_events.get(root, 0) > 0
            assert all(recheck for _, recheck in calls)
    finally:
        prep.close()


def test_watcher_backlog_overflow_requires_content_reconciliation(tmp_path, monkeypatch):
    from local_ai_hub import preprocess_registry

    monkeypatch.setattr(preprocess_registry, "_MAX_DIRTY_PATHS_PER_ROOT", 2)
    root = tmp_path / "repo"
    root.mkdir()
    paths = [root / f"file_{i}.py" for i in range(3)]
    for path in paths:
        path.write_text("x = 1", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    root_key = str(root.resolve())
    prep.register(root_key)
    prep._background_work_allowed = lambda: True
    prep._watcher_active = True
    prep._watched_roots = frozenset({root_key})
    try:
        assert prep._watcher_covers(root_key)
        revision = prep._watch_revisions.get(root_key, 0)
        for path in paths:
            assert prep.notify_path_changed(str(path), root_hint=root_key, watcher_event="modified")
        assert len(prep._dirty_paths[root_key]) == 2
        assert prep._missed_watch_events[root_key] == 1
        assert root_key in prep._missed_watch_content
        assert not prep._watcher_covers(root_key)
        # The durable content recheck also advances the revision.
        assert prep._watch_revisions[root_key] >= revision + len(paths)
        row = prep._project_row(root_key)
        assert row["inventory_content_recheck_generation"] == row["inventory_request_generation"] > 0
    finally:
        prep.close()
