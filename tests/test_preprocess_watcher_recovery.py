import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_iocp_preprocess_watch_requires_arm_and_reconciles_loss(tmp_path, monkeypatch):
    from local_ai_hub import iocp_file_watcher
    from local_ai_hub.preprocess_scheduler import _IOCPPreprocessObserver

    callbacks = []
    lost = []
    events = []

    class FakeWatcher:
        def __init__(self, path, **kwargs):
            assert kwargs["notify_initial_arm"] is True
            assert kwargs["queue_events"] is False
            self.callback = kwargs["callback"]
            callbacks.append(self.callback)

        def start(self):
            self.callback(SimpleNamespace(action="watcher_rearmed"))

        def stop(self):
            pass

    monkeypatch.setattr(iocp_file_watcher, "IOCPFileWatcher", FakeWatcher)
    handler = SimpleNamespace(on_events_lost=lost.append, on_any_event=events.append)
    observer = _IOCPPreprocessObserver()
    root = str(tmp_path)
    assert not observer.covers(root)
    watch = observer.schedule(handler, root, recursive=True)
    assert observer.covers(root)
    callbacks[0](SimpleNamespace(action="watcher_error"))
    assert not observer.covers(root)
    callbacks[0](SimpleNamespace(action="watcher_rearmed"))
    assert observer.covers(root)
    assert [event.action for event in lost] == ["watcher_error"]
    # An unsolicited rearm still requires reconciliation, but a reported loss
    # must not request the same inventory twice.
    callbacks[0](SimpleNamespace(action="watcher_rearmed"))
    assert [event.action for event in lost] == ["watcher_error", "watcher_rearmed"]
    callbacks[0](SimpleNamespace(action="modified", path=str(tmp_path / "source.py")))
    assert events[0].event_type == "modified"
    observer.unschedule(watch)
    assert not observer.covers(root)


def test_iocp_deleted_ignored_path_does_not_request_inventory(tmp_path, monkeypatch):
    from local_ai_hub import iocp_file_watcher
    from local_ai_hub.preprocess_scheduler import _IOCPPreprocessObserver

    callbacks = []

    class FakeWatcher:
        def __init__(self, path, **kwargs):
            callbacks.append(kwargs["callback"])

        def start(self):
            callbacks[-1](SimpleNamespace(action="watcher_rearmed"))

        def stop(self):
            pass

    monkeypatch.setattr(iocp_file_watcher, "IOCPFileWatcher", FakeWatcher)
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep.repo_tools = SimpleNamespace(ignore_dirs={".git"})
    prep._background_work_allowed = lambda: True
    prep.request_project_inventory = MagicMock(return_value=True)
    handler = SimpleNamespace(_preprocessor=prep, on_any_event=lambda event: None)
    observer = _IOCPPreprocessObserver()
    observer.schedule(handler, str(tmp_path), recursive=True)
    callbacks[0](SimpleNamespace(action="deleted", path=str(tmp_path / ".git" / "index.lock")))
    prep.request_project_inventory.assert_not_called()
    callbacks[0](SimpleNamespace(action="deleted", path=str(tmp_path / "source.py")))
    prep.request_project_inventory.assert_called_once_with(str(tmp_path.resolve()), content_recheck=False)


def test_managed_state_events_do_not_requeue_inventory(tmp_path):
    root = tmp_path / "repo"
    state = root / "state"
    state.mkdir(parents=True)
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep.state_dir = state
    prep.repo_tools = SimpleNamespace(ignore_dirs=set(), special_filenames=set(), extensions={".json"})
    prep._background_work_allowed = lambda: True
    prep.request_project_inventory = MagicMock(return_value=True)
    assert prep._watch_relevant(root, state / "status.json") is None
    assert not prep.notify_directory_changed(str(root), [str(state / "preprocess.sqlite3-wal")])
    prep.request_project_inventory.assert_not_called()
    assert prep.notify_directory_changed(str(root), [str(root / "source.py")], content_recheck=False)
    prep.request_project_inventory.assert_called_once_with(str(root.resolve()), content_recheck=False)


def test_iocp_preprocess_watch_failed_initial_arm_is_not_covered(tmp_path, monkeypatch):
    from local_ai_hub import iocp_file_watcher
    from local_ai_hub.preprocess_scheduler import _IOCPPreprocessObserver

    stopped = []

    class FakeWatcher:
        def __init__(self, path, **kwargs):
            self.callback = kwargs["callback"]

        def start(self):
            self.callback(SimpleNamespace(action="watcher_error"))

        def stop(self):
            stopped.append(True)

    monkeypatch.setattr(iocp_file_watcher, "IOCPFileWatcher", FakeWatcher)
    handler = SimpleNamespace(on_events_lost=lambda event: None)
    observer = _IOCPPreprocessObserver()
    root = str(tmp_path)
    with pytest.raises(OSError, match="did not arm"):
        observer.schedule(handler, root, recursive=True)
    assert stopped == [True]
    assert not observer.covers(root)


def test_windows_iocp_without_watchdog_retries_failed_root(tmp_path, monkeypatch):
    from local_ai_hub import iocp_file_watcher

    roots = [tmp_path / "a", tmp_path / "b"]
    for root in roots:
        root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    for root in roots:
        assert prep.register(str(root))["success"]
    prep._background_work_allowed = lambda: True
    attempts = []

    class FakeWatcher:
        def __init__(self, path, **kwargs):
            self.path = path
            self.callback = kwargs["callback"]

        def start(self):
            attempts.append(self.path)
            self.callback(SimpleNamespace(action="watcher_error" if self.path == str(roots[0]) else "watcher_rearmed"))

        def stop(self):
            pass

    class Stop:
        done = False

        def is_set(self):
            return self.done

        def set(self):
            self.done = True

        def wait(self, timeout):
            assert not prep._watcher_covers(str(roots[0]))
            assert prep._watcher_covers(str(roots[1]))
            self.done = True

    monkeypatch.setattr(iocp_file_watcher, "IOCPFileWatcher", FakeWatcher)
    monkeypatch.setattr("local_ai_hub.preprocess_scheduler._use_iocp_preprocess_watcher", lambda: True)
    monkeypatch.setitem(sys.modules, "watchdog.observers", None)
    monkeypatch.setitem(sys.modules, "watchdog.events", None)
    prep._stop = Stop()
    try:
        prep._fs_watcher_loop()
        assert attempts == list(map(str, roots))
        assert not prep._watched_roots
        assert prep._iocp_preprocess_observer is None
        assert not prep._watcher_active
    finally:
        prep.close()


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
            assert isinstance(handler, Handler)
            assert prep._iocp_preprocess_observer is None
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
    monkeypatch.setattr("local_ai_hub.preprocess_scheduler._use_iocp_preprocess_watcher", lambda: False)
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


def test_dirty_watcher_path_redirects_next_phase_to_inventory(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "new.py"
    source.write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    prep._background_work_allowed = lambda: True
    monkeypatch.setattr(prep, "_yield", lambda: False)
    root_key = str(root.resolve())
    try:
        prep.register(root_key)
        prep._set_project(root_key, status="queued", phase="hash")
        assert prep.notify_path_changed(str(source), root_hint=root_key, watcher_event="created")
        row = dict(prep._project_row(root_key))
        assert row["phase"] == "hash"

        next_phase_calls = []
        monkeypatch.setattr(prep, "_step_hash", lambda _row: next_phase_calls.append("hash") or True)
        assert prep._step(row)

        assert next_phase_calls == []
        assert prep._project_row(root_key)["phase"] == "inventory"
        assert prep._dirty_paths_pending(root_key)
    finally:
        prep.close()


def test_dirty_watcher_path_between_check_and_claim_redirects_before_phase(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "new.py"
    source.write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    prep._background_work_allowed = lambda: True
    monkeypatch.setattr(prep, "_yield", lambda: False)
    root_key = str(root.resolve())
    try:
        prep.register(root_key)
        prep._set_project(root_key, status="queued", phase="hash")
        row = dict(prep._project_row(root_key))

        original_claim = prep._claim_project_step

        def claim_then_notify(path, phase, snapshot):
            assert snapshot == row
            claimed = original_claim(path, phase, snapshot)
            assert prep.notify_path_changed(str(source), root_hint=root_key, watcher_event="created")
            return claimed

        monkeypatch.setattr(prep, "_claim_project_step", claim_then_notify)
        next_phase_calls = []
        monkeypatch.setattr(prep, "_step_hash", lambda _row: next_phase_calls.append("hash") or True)
        assert prep._step(row)

        assert next_phase_calls == []
        assert prep._project_row(root_key)["phase"] == "inventory"
        assert prep._dirty_paths_pending(root_key)
    finally:
        prep.close()


def test_incomplete_inventory_waits_for_explicit_request(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    prep._background_work_allowed = lambda: True
    root_key = str(root.resolve())
    # Use the actual project policy. Size-limited listings still evaluate
    # force-included paths before deciding whether any files can be indexed.
    monkeypatch.setattr("local_ai_hub.preprocess_status._metadata_only_worktree_alias", lambda _root: False)
    monkeypatch.setattr(prep, "_wait_for_parent_preprocessing", lambda _root: False)
    monkeypatch.setattr(prep, "_defer_missing_project_root", lambda _root: False)
    inventory_calls = []
    monkeypatch.setattr(prep.repo_tools, "file_inventory", lambda *_args, **_kwargs: inventory_calls.append(True) or {
        "success": True,
        "complete": False,
        "inventory_status": {"reasons": ["oversized_file"]},
    })
    try:
        prep.register(root_key)
        row = dict(prep._project_row(root_key))
        assert prep._step_inventory(row) is False
        parked = prep._project_row(root_key)
        assert inventory_calls, parked["last_error"]
        assert parked["status"] == "waiting"
        assert parked["last_error"] == "inventory_incomplete:oversized_file"
        assert prep._next_cpu_project() is None
        assert prep._next_cpu_project(rebalance=False) is None

        assert prep.request_project_inventory(root_key)
        queued = prep._project_row(root_key)
        assert queued["status"] == "queued"
        assert queued["retry_after"] == 0
        assert prep._next_cpu_project(rebalance=False)["root"] == root_key

        def request_during_scan(*args, **kwargs):
            assert prep.request_project_inventory(root_key, content_recheck=True)
            return {"success": True, "complete": False, "inventory_status": {"reasons": ["oversized_file"]}}

        monkeypatch.setattr(prep.repo_tools, "file_inventory", request_during_scan)
        assert not prep._step_inventory(dict(queued))
        latest = prep._next_cpu_project()
        assert latest is not None
        assert latest["inventory_request_generation"] > queued["inventory_request_generation"]
        assert latest["inventory_content_recheck_generation"] == latest["inventory_request_generation"]
    finally:
        prep.close()


@pytest.mark.parametrize("outcome", ["recovered", "persistent", "restart"])
def test_inventory_stat_error_has_one_delayed_retry(tmp_path, monkeypatch, outcome):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "file.py").write_text("value = 1", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    tools = RepositoryTools(config)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, tools)
    prep.enabled = True
    prep._background_work_allowed = lambda: True
    root_key = str(root.resolve())
    original = tools.file_inventory
    failure = {"success": True, "complete": False, "inventory_status": {"reasons": ["inventory_error"]}}
    monkeypatch.setattr(tools, "file_inventory", lambda *a, **k: failure)
    monkeypatch.setattr(prep, "_wait_for_parent_preprocessing", lambda root: False)
    try:
        prep.register(root_key)
        assert prep.request_project_inventory(root_key)
        if outcome == "restart":
            prep._set_project(root_key, status="waiting", phase="inventory", retry_after=0,
                              next_check_at=0, last_error="inventory_incomplete:inventory_error")
            prep._inventory_recovery_checked = False
        else:
            assert not prep._step_inventory(dict(prep._project_row(root_key)))
        assert prep._next_cpu_project() is None
        pending = prep._project_row(root_key)
        assert pending["retry_after"] == pending["next_check_at"] > 0
        assert pending["inventory_request_generation"] > pending["inventory_completed_generation"]
        # Expire the deadline without sleeping or changing the process clock.
        prep._set_project(root_key, retry_after=1, next_check_at=1)
        retry = dict(prep._next_cpu_project())
        assert retry["root"] == root_key
        if outcome == "persistent":
            assert not prep._step_inventory(retry)
            assert prep._next_cpu_project() is None
            prep._inventory_recovery_checked = False
            assert prep._next_cpu_project() is None
            assert prep.request_project_inventory(root_key)
            retry = dict(prep._next_cpu_project())
        monkeypatch.setattr(tools, "file_inventory", original)
        assert prep._step_inventory(retry)
        recovered = prep._project_row(root_key)
        assert recovered["inventory_request_generation"] == recovered["inventory_completed_generation"]
        assert recovered["phase"] != "inventory"
    finally:
        prep.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows directory change notifications")
def test_windows_watcher_recovers_oversized_inventory_after_shrink(tmp_path):
    import threading
    import time

    pytest.importorskip("watchdog.observers")
    root = tmp_path / "repo"
    root.mkdir()
    key = str(root.resolve())
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "security": {"allowed_roots": [key]},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    tools = RepositoryTools(config)
    source = root / "oversized.py"
    source.write_bytes(b"#" * (tools.max_file_bytes + 1))
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, tools)
    prep.enabled = True
    prep._background_work_allowed = lambda: True
    watcher = threading.Thread(target=prep._fs_watcher_loop, daemon=True)

    def wait_until(condition):
        deadline = time.monotonic() + 10
        while not condition():
            assert watcher.is_alive() and time.monotonic() < deadline, dict(prep._project_row(key))
            time.sleep(0.05)

    try:
        prep.register(key)
        watcher.start()
        # Establish coverage first so initial attachment cannot be the wakeup.
        wait_until(lambda: prep._watcher_covers(key))
        assert not prep._step_inventory(dict(prep._project_row(key)))
        parked = prep._project_row(key)
        assert parked["status"] == "waiting"
        assert parked["last_error"] == "inventory_incomplete:oversized_file"
        assert prep._next_cpu_project(rebalance=False) is None
        generation = parked["inventory_request_generation"]

        with source.open("r+b") as stream:
            stream.truncate(10)
        wait_until(lambda: prep._dirty_paths_pending(key) and prep._project_row(key)["status"] == "queued")
        selected = prep._next_cpu_project(rebalance=False)
        assert selected and selected["root"] == key and selected["phase"] == "inventory"
        assert selected["inventory_request_generation"] == generation
        assert prep._step_inventory(dict(selected))
        recovered = prep._project_row(key)
        assert recovered["phase"] == "hash" and not recovered["last_error"]
        assert recovered["inventory_completed_generation"] == generation
    finally:
        prep._stop.set()
        if watcher.ident is not None:
            watcher.join(timeout=5)
        prep.close()
        assert not watcher.is_alive()


def test_watcher_change_requeues_parked_incomplete_inventory(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "source.py"
    source.write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    prep._background_work_allowed = lambda: True
    root_key = str(root.resolve())
    try:
        prep.register(root_key)
        prep._set_project(
            root_key,
            status="waiting",
            phase="inventory",
            retry_after=0,
            next_check_at=0,
            last_error="inventory_incomplete:oversized_file",
        )
        before_generation = prep._project_row(root_key)["inventory_request_generation"]

        assert prep.notify_path_changed(str(source), root_hint=root_key, watcher_event="modified")

        queued = prep._project_row(root_key)
        assert queued["status"] == "queued"
        assert queued["phase"] == "inventory"
        assert queued["last_error"] == "inventory_incomplete:oversized_file"
        assert queued["inventory_request_generation"] == before_generation
        assert prep._dirty_paths_pending(root_key)
        assert prep._next_cpu_project(rebalance=False)["root"] == root_key
    finally:
        prep.close()
