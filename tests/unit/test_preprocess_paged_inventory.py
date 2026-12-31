from types import SimpleNamespace
from contextlib import closing

import pytest

from local_ai_hub import preprocess_inventory
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.fixture
def inventory_project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "search": {"prefer_git_files": False},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
        "security": {"allowed_roots": [str(tmp_path)]},
    }
    tools = RepositoryTools(config)
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, tools)
    pre.enabled = True
    monkeypatch.setattr(pre, "_yield", lambda: False)
    assert pre.register(str(root))["success"]
    try:
        yield root, pre, tools
    finally:
        pre.close()


def refs(pre, root):
    with pre._db_lock, closing(pre._connect()) as con:
        return {r[0] for r in con.execute("SELECT path FROM file_refs WHERE root=?", (str(root),))}


def step(pre, root):
    return pre._step_inventory(dict(pre._project_row(str(root))))


def test_paged_inventory_keeps_refs_until_verified_and_restarts_after_crash(inventory_project, monkeypatch):
    root, pre, tools = inventory_project
    for name in ("a.py", "b.py", "c.py", "d.py"):
        (root / name).write_text("x = 1\n", encoding="utf-8")
    assert step(pre, root)
    assert refs(pre, root) == {"a.py", "b.py", "c.py", "d.py"}
    tools.max_files = 2
    pre._set_project(str(root), phase="inventory", status="running")
    (root / "d.py").unlink()
    assert step(pre, root)  # collection page
    assert refs(pre, root) == {"a.py", "b.py", "c.py", "d.py"}
    assert step(pre, root)  # collection finished
    assert step(pre, root)  # verification page
    monkeypatch.setattr(preprocess_inventory, "_INVENTORY_PROCESS", "new-process")
    (root / "a.py").write_text("x = 123456\n", encoding="utf-8")
    assert step(pre, root)  # restart verification and detect change
    assert refs(pre, root) == {"a.py", "b.py", "c.py", "d.py"}
    for _ in range(10):
        assert step(pre, root)
        if pre._project_row(str(root))["phase"] == "hash":
            break
    assert refs(pre, root) == {"a.py", "b.py", "c.py"}
    assert pre._project_row(str(root))["phase"] == "hash"


def test_changed_page_never_deletes_existing_refs(inventory_project):
    root, pre, tools = inventory_project
    for name in ("a.py", "b.py", "c.py", "d.py"):
        (root / name).write_text("x = 1\n", encoding="utf-8")
    assert step(pre, root)
    tools.max_files = 2
    pre._set_project(str(root), phase="inventory", status="running")
    (root / "d.py").unlink()
    assert step(pre, root)
    assert step(pre, root)
    (root / "a.py").write_text("different = True\n", encoding="utf-8")
    assert step(pre, root)  # mismatch discards staging only
    assert refs(pre, root) == {"a.py", "b.py", "c.py", "d.py"}
    for _ in range(10):
        assert step(pre, root)
        if pre._project_row(str(root))["phase"] == "hash":
            break
    assert refs(pre, root) == {"a.py", "b.py", "c.py"}
    with pre._db_lock, closing(pre._connect()) as con:
        assert all(r[0] == 1 for r in con.execute(
            "SELECT needs_hash FROM file_refs WHERE root=?", (str(root),)))


@pytest.mark.parametrize("concurrent", [False, True])
def test_oversized_and_file_limit_preserve_old_refs_during_change(inventory_project, monkeypatch, concurrent):
    root, pre, tools = inventory_project
    for name in ("a.py", "b.py", "c.py", "d.py"):
        (root / name).write_text("x = 1\n", encoding="utf-8")
    assert step(pre, root)
    tools.max_files = 2
    tools.max_file_bytes = 8
    (root / "a.py").write_text("x = 1234567890\n", encoding="utf-8")
    (root / "d.py").unlink()
    (root / "e.py").write_text("x = 1\n", encoding="utf-8")
    pre._set_project(str(root), phase="inventory", status="running")
    partial = tools.file_inventory(str(root), include_hashes=False)
    assert {"oversized_file", "file_limit"} <= set(partial["inventory_status"]["reasons"])
    before = pre._project_row(str(root))["inventory_request_generation"]
    write = pre._set_project

    def request_before_park(key, **values):
        if concurrent and values.get("last_error") == "inventory_incomplete:oversized_file":
            assert pre.request_project_inventory(key, content_recheck=True)
        return write(key, **values)

    monkeypatch.setattr(pre, "_set_project", request_before_park)
    for _ in range(12):
        progressed = step(pre, root)
        assert refs(pre, root) == {"a.py", "b.py", "c.py", "d.py"}
        if not progressed:
            break
    row = pre._project_row(str(root))
    assert row["phase"] == "inventory"
    if concurrent:
        # A request during an active scan keeps the worker running.
        assert row["status"] == "running"
        assert row["inventory_request_generation"] > before
        assert row["inventory_content_recheck_generation"] == row["inventory_request_generation"]
        (root / "a.py").write_text("x = 2\n", encoding="utf-8")
        for _ in range(12):
            assert step(pre, root)
            resumed = pre._project_row(str(root))
            if resumed["phase"] == "hash":
                break
        assert resumed["phase"] == "hash"
        assert resumed["inventory_completed_generation"] == row["inventory_request_generation"]
        assert refs(pre, root) == {"a.py", "b.py", "c.py", "e.py"}
        return
    assert row["last_error"] == "inventory_incomplete:oversized_file"
    assert row["status"] == "waiting"
    assert row["retry_after"] == row["next_check_at"] == 0
    assert pre.request_project_inventory(str(root), content_recheck=True)
    queued = pre._project_row(str(root))
    assert queued["status"] == "queued"
    assert queued["inventory_request_generation"] > row["inventory_request_generation"]


@pytest.mark.parametrize("max_files", [2, 20])
def test_size_gap_keeps_eligible_progress_out_of_inventory_totals_until_recovery(inventory_project, max_files):
    from local_ai_hub.preprocess_status import _derive_preprocess_status

    root, pre, tools = inventory_project
    tools.max_files = max_files
    tools.max_file_bytes = 8
    for name in ("a.py", "b.py", "c.py"):
        (root / name).write_bytes(b"x = 1")
    large = root / "large.py"
    large.write_bytes(b"x = 123456789")

    def inventory():
        for _ in range(12):
            assert step(pre, root)
            if pre._project_row(str(root))["phase"] == "hash":
                break
        result = _derive_preprocess_status(pre, selected_roots=(str(root),), include_global_metrics=False)
        return result["projects"][0], result["registered_content_summary"]

    partial, totals = inventory()
    assert partial["phase"] == "hash" and partial["files"] == 3
    assert partial["content_coverage"]["inventory_state"] == "unknown"
    assert partial["inventory_size_gap"] is True and not partial["content_ready"]
    assert totals["inventory_unknown"] == 1
    assert totals["observed_inventory_files"] is None

    # A restored, contradictory checkpoint must not certify the retained subset.
    with closing(pre._connect()) as db, db:
        db.execute("UPDATE projects SET status='complete',phase='complete' WHERE root=?", (str(root),))
        db.execute("UPDATE file_refs SET needs_hash=0,content_hash='old',card_key='old' WHERE root=?", (str(root),))
    restored = _derive_preprocess_status(pre, selected_roots=(str(root),), include_global_metrics=False)
    project = restored["projects"][0]
    assert project["status"] == "stale" and project["content_ready"] is False
    assert project["error_code"] == "inventory_incomplete"
    assert restored["registered_content_summary"]["configured_phases_complete"] == 0

    pre._set_project(str(root), phase="complete", status="complete")
    assert pre._project_row(str(root))["phase"] == "inventory"
    large.write_bytes(b"x = 2")
    assert pre.request_project_inventory(str(root), content_recheck=True)
    recovered, totals = inventory()
    assert not recovered.get("inventory_size_gap")
    assert recovered["content_coverage"]["inventory_state"] == "known_nonempty"
    assert totals["inventory_unknown"] == 0 and totals["observed_inventory_files"] == 4


@pytest.mark.parametrize("during", ["claim", "completion"])
def test_new_inventory_request_survives_size_gap_wait(inventory_project, monkeypatch, during):
    root, pre, tools = inventory_project
    key = str(root)
    tools.max_file_bytes = 8
    (root / "small.py").write_bytes(b"x = 1")
    large = root / "large.py"
    large.write_bytes(b"x = 123456789")
    assert step(pre, root)
    pre._set_project(key, phase="modules", status="running")
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
    from local_ai_hub.preprocess_storage import PreprocessStorageMixin

    original = PreprocessStorageMixin._set_project
    requested = []

    def race(self, path, **kwargs):
        # Commit a new request after the decision to wait, before its SQL write.
        if self is pre and kwargs.get("last_error") == "inventory_incomplete:oversized_file":
            requested.append(True)
            large.write_bytes(b"x = 2")
            assert pre.request_project_inventory(key, content_recheck=True)
        return original(self, path, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(PreprocessStorageMixin, "_set_project", race)
        if during == "claim":
            assert not pre._step(dict(pre._project_row(key)))
        else:
            pre._set_project(key, phase="complete", status="complete")
    assert requested
    pending = pre._project_row(key)
    assert pending["inventory_request_generation"] > pending["inventory_completed_generation"]
    assert pending["status"] in {"queued", "running"} and pending["retry_after"] == 0
    assert pre._step(dict(pending))
    assert pre._project_row(key)["phase"] == "inventory"
    assert step(pre, root)
    assert refs(pre, root) == {"small.py", "large.py"}
    assert pre._project_row(key)["inventory_completed_generation"] == pending["inventory_request_generation"]


@pytest.mark.parametrize("lost_write", [False, True])
def test_watcher_correction_wakes_size_gap_before_retry(inventory_project, monkeypatch, lost_write):
    root, pre, tools = inventory_project
    key = str(root)
    tools.max_file_bytes = 8
    (root / "small.py").write_bytes(b"x = 1")
    large = root / "large.py"
    large.write_bytes(b"x = 123456789")
    assert step(pre, root)
    pre._set_project(key, phase="complete", status="complete")
    parked = pre._project_row(key)
    assert parked["status"] == "waiting" and parked["retry_after"] > 0
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
    large.write_bytes(b"x = 2")
    with monkeypatch.context() as patch:
        if lost_write:
            def unavailable(*args, **kwargs):
                raise TimeoutError("writer busy")
            patch.setattr(pre, "_write_retry", unavailable)
        assert pre.notify_path_changed(str(large), root_hint=key, watcher_event="modified")
    assert pre._dirty_paths_pending(key)
    if lost_write:
        assert pre._project_row(key)["status"] == "waiting"
        assert pre.notify_path_changed(str(large), root_hint=key, watcher_event="modified")
    else:
        assert pre._project_row(key)["retry_after"] == 0
    selected = pre._next_cpu_project()
    assert selected is not None and selected["root"] == key and selected["phase"] == "inventory"
    assert pre._step(dict(selected))
    assert refs(pre, root) == {"small.py", "large.py"}


@pytest.mark.parametrize("paused", [False, True])
def test_retained_dirty_paths_preserve_other_backoff_and_operator_pause(inventory_project, paused):
    import time

    root, pre, _ = inventory_project
    key = str(root)
    deadline = time.time() + 300
    reason = "inventory_incomplete:oversized_file" if paused else "inventory_incomplete:inventory_error"
    pre._set_project(key, phase="inventory", status="waiting", paused=int(paused),
                     last_error=reason, retry_after=deadline, next_check_at=deadline)
    with pre._dirty_lock:
        pre._dirty_paths[key] = {"small.py"}
    assert pre._next_cpu_project() is None
    row = pre._project_row(key)
    assert row["retry_after"] == deadline and bool(row["paused"]) is paused
    assert row["last_error"] == reason


def test_watcher_cannot_clear_damaged_size_gap_deadline(inventory_project, monkeypatch):
    root, pre, _ = inventory_project
    key = str(root)
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
    source = root / "small.py"
    source.write_bytes(b"x = 1")
    pre._set_project(key, phase="inventory", status="waiting",
                     last_error="inventory_incomplete:oversized_file", retry_after="broken", next_check_at=0)
    assert pre.notify_path_changed(str(source), root_hint=key, watcher_event="modified")
    assert pre._project_row(key)["retry_after"] == "broken"


@pytest.mark.parametrize("changed", [True, False])
@pytest.mark.parametrize("watch", ["disabled", "uncovered", "attached"])
def test_restart_reconciles_parked_size_gap_once(tmp_path, monkeypatch, changed, watch):
    import time

    root = tmp_path / "project"
    root.mkdir()
    key = str(root)
    source = root / "orders.py"
    source.write_bytes(b"x = 1")
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": watch != "disabled",
                          "require_project_markers": False, "reject_temp_projects": False},
        "security": {"allowed_roots": [str(tmp_path)]},
    }

    def open_worker():
        tools = RepositoryTools(config)
        tools.max_file_bytes = 8
        pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                                  SimpleNamespace(background_allowed=lambda: True), None, tools)
        pre.enabled = True
        pre._background_work_allowed = lambda: True
        pre._yield = lambda: False
        return pre

    pre = open_worker()
    try:
        assert pre.register(key)["success"]
        assert step(pre, root)
        assert pre._step_hash(dict(pre._project_row(key)))
        pre._set_project(key, phase="inventory", status="queued")
        source.write_bytes(b"x = 123456789")
        assert not step(pre, root)
        parked = pre._project_row(key)
        assert parked["last_error"] == "inventory_incomplete:oversized_file"
        assert not parked["retry_after"] and pre._next_cpu_project() is None
    finally:
        pre.close()

    if changed:
        source.write_bytes(b"x = 2")
    pre = open_worker()
    try:
        if watch != "disabled":
            pending = pre._project_row(key)
            assert pending["retry_after"] == pending["next_check_at"] > time.time()
            assert pre._next_cpu_project() is None
            if watch == "attached":
                assert pre.request_project_inventory(key, content_recheck=True)
            else:
                monkeypatch.setattr(time, "time", lambda: pending["retry_after"] + 1)
        ready = pre._next_cpu_project()
        assert ready is not None and ready["root"] == key and ready["phase"] == "inventory"
        assert ready["inventory_request_generation"] > parked["inventory_request_generation"]
        assert ready["inventory_content_recheck_generation"] == ready["inventory_request_generation"]
        assert pre._step(dict(ready)) is changed
        assert refs(pre, root) == {"orders.py"}
        if changed:
            assert pre._project_row(key)["phase"] == "hash"
        else:
            assert pre._project_row(key)["status"] == "waiting"
            assert pre._next_cpu_project() is None
    finally:
        pre.close()


def test_new_oversized_file_keeps_project_incomplete(inventory_project):
    root, pre, tools = inventory_project
    for name in ("a.py", "b.py", "c.py"):
        (root / name).write_text("x = 1\n", encoding="utf-8")
    (root / "large.py").write_text("x = 1234567890\n", encoding="utf-8")
    tools.max_files = 2
    tools.max_file_bytes = 8
    for _ in range(12):
        assert step(pre, root)
        if pre._project_row(str(root))["phase"] == "hash":
            break
    assert refs(pre, root) == {"a.py", "b.py", "c.py"}
    pre._set_project(str(root), phase="complete", status="complete")
    row = pre._project_row(str(root))
    assert row["phase"] == "inventory" and row["status"] == "waiting"
    assert row["last_error"] == "inventory_incomplete:oversized_file"
