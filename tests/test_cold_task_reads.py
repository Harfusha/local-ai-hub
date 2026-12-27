import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Lock
from types import SimpleNamespace

import pytest

from local_ai_hub import project_identity, repo_agent_state


def test_task_warmup_is_scoped_and_coalesces_writes():
    from threading import Event
    from types import SimpleNamespace
    from local_ai_hub.agent_task_plan import TaskPlanSyncMixin

    writer = TaskPlanSyncMixin()
    scope = {"repo_root": "other"}
    task = SimpleNamespace(checkpoint=SimpleNamespace(state_data={"_agent_task_scope": scope}))
    wake = Event()
    writer._projection_warmup = ("installed", wake)
    writer._notify_projection_warmup(task)
    assert not wake.is_set()
    scope["repo_root"] = "installed"
    writer._notify_projection_warmup(task)
    writer._notify_projection_warmup(task)
    assert wake.is_set()
    wake.clear()
    assert not wake.is_set()


def test_bulk_rollback_check_rechecks_new_intent(tmp_path):
    import pytest
    from local_ai_hub import agent_task_rollback as rollback

    root = str(tmp_path)
    tasks = ["first", "second"]
    rollback.assert_no_pending_rollbacks(root, tasks)
    intent = rollback._intent_path(root, "second")
    intent.parent.mkdir(parents=True)
    rollback.assert_no_pending_rollbacks(root, tasks)
    intent.touch()
    rollback.assert_no_pending_rollbacks(root, ["first"])
    with pytest.raises(rollback.TaskRollbackRecoveryError):
        rollback.assert_no_pending_rollbacks(root, tasks)


def test_source_snapshot_parallel_scan_preserves_order_and_content(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for i in range(260):
        (tmp_path / f"{i}.txt").write_bytes(str(i).encode())
    (tmp_path / "large.txt").write_bytes(b"x" * 140000)
    scanner = project_identity._snapshot_entries
    monkeypatch.setattr(project_identity, "_snapshot_entries",
                        lambda paths: ((raw, path, None) for raw, path in paths))
    expected = project_identity.repository_snapshot_id(tmp_path)
    monkeypatch.setattr(project_identity, "_snapshot_entries", scanner)
    assert expected == project_identity.repository_snapshot_id(tmp_path)
    (tmp_path / "42.txt").write_bytes(b"43")
    assert expected != project_identity.repository_snapshot_id(tmp_path)


def test_waiters_recheck_in_parallel_after_one_writer(tmp_path, monkeypatch):
    count = 4
    initial = Barrier(count, timeout=10)
    recheck = Barrier(count - 1, timeout=10)
    writes = []
    lock = Lock()

    class Store:
        def __init__(self, *args, **kwargs):
            pass

        def read_epoch(self):
            return "epoch"

    def generation(root):
        initial.wait()
        return ("test",)

    def rebuild(*args):
        with lock:
            writes.append(args)
        return {"success": True}

    monkeypatch.setattr(repo_agent_state, "RepoKnowledgeStore", Store)
    monkeypatch.setattr(repo_agent_state, "_projection_generation", generation)
    monkeypatch.setattr(repo_agent_state, "_rebuild_after_projection_miss", rebuild)
    original = repo_agent_state._check_projection

    def check(root, state):
        if writes:
            recheck.wait()
            return {"success": True}
        return original(root, state)

    monkeypatch.setattr(repo_agent_state, "_check_projection", check)
    with ThreadPoolExecutor(count) as pool:
        results = list(pool.map(lambda _: repo_agent_state.ensure_agent_state_projection_current(
            tmp_path, tmp_path), range(count)))
    assert all(result["success"] for result in results)
    assert len(writes) == 1


def test_projection_watch_does_not_cache_before_first_arm(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root = tmp_path / "repo"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    callbacks = []

    def create_watcher(_metadata_root, callback):
        callbacks.append(callback)
        return object()

    monkeypatch.setattr(repo_agent_state, "_create_projection_watcher", create_watcher)
    watch = repo_agent_state._ProjectionGenerationWatch(root)
    scans = []

    def scan():
        scans.append(1)
        return (len(scans),)

    assert watch.get_generation(None, scan) == (1,)
    assert watch.get_generation(None, scan) == (2,)
    callbacks[0](SimpleNamespace(path=str(metadata), action="watcher_rearmed"))
    assert watch.get_generation(None, scan) == (3,)
    assert watch.get_generation(None, scan) == (3,)


def test_projection_watch_rejects_repeated_changes_during_scan(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root = tmp_path / "repo"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)

    def create_watcher(path, callback):
        callback(SimpleNamespace(path=str(path), action="watcher_rearmed"))
        return SimpleNamespace(stop=lambda: None)

    monkeypatch.setattr(repo_agent_state, "_create_projection_watcher", create_watcher)
    watch = repo_agent_state._ProjectionGenerationWatch(root)
    scans = []

    def changing_scan():
        scans.append(True)
        watch._on_event(SimpleNamespace(path=str(metadata / "project.json"), action="modified"))
        return ("unstable",)

    with pytest.raises(RuntimeError, match="changed during generation scan"):
        watch.get_generation(None, changing_scan)
    # Startup notifications may require up to four bounded scan attempts.
    assert len(scans) == 4
    assert watch.generation is None
    assert watch.get_generation(None, lambda: ("stable",)) == ("stable",)


def test_unstable_projection_returns_retryable_diagnostic(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(repo_agent_state, "RepoKnowledgeStore",
                        lambda *args, **kwargs: SimpleNamespace(read_epoch=lambda: None))

    def unstable(_root):
        raise repo_agent_state._ProjectionScanUnstable("Canonical projection changed during generation scan")

    monkeypatch.setattr(repo_agent_state, "_projection_generation_for_projection", unstable)
    result = repo_agent_state._check_projection(tmp_path, tmp_path / "state")
    assert result["success"] is False
    assert result["error_code"] == "projection_generation_unstable"
    assert result["retryable"] is True


def test_projection_watch_reconciles_silent_event_loss(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root = tmp_path / "repo"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    manifest = metadata / "project.json"
    manifest.write_text('{"revision":1}', encoding="utf-8")
    clock = [100.0]
    monkeypatch.setattr(repo_agent_state, "_projection_cache_clock", lambda: clock[0])

    def create_watcher(path, callback):
        callback(SimpleNamespace(path=str(path), action="watcher_rearmed"))
        return SimpleNamespace(stop=lambda: None)

    monkeypatch.setattr(repo_agent_state, "_create_projection_watcher", create_watcher)
    watch = repo_agent_state._ProjectionGenerationWatch(root)
    scans = []

    def scan():
        scans.append(True)
        return (manifest.read_text(encoding="utf-8"),)

    assert watch.get_generation(None, scan) == ('{"revision":1}',)
    manifest.write_text('{"revision":2}', encoding="utf-8")  # No callback delivered.
    clock[0] += repo_agent_state._PROJECTION_MAX_CACHE_AGE_SECONDS - 0.1
    assert watch.get_generation(None, scan) == ('{"revision":1}',)
    clock[0] += 0.1
    assert watch.get_generation(None, scan) == ('{"revision":2}',)
    assert len(scans) == 2


def test_projection_watch_caches_warm_inventory_and_invalidates_direct_edit(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root = tmp_path / "repo"
    metadata = root / ".local-ai-hub"
    task_dir = metadata / "agent-os" / "tasks"
    task_dir.mkdir(parents=True)
    (metadata / "project.json").write_text("{}", encoding="utf-8")
    task_file = task_dir / "task.json"
    task_file.write_text('{"revision":1}', encoding="utf-8")

    watcher_events = {}

    class Watcher:
        def __init__(self, callback):
            self.callback = callback

        def stop(self):
            pass

    def create_watcher(_metadata_root, callback):
        watcher = Watcher(callback)
        watcher_events["watcher"] = watcher
        callback(SimpleNamespace(path=str(_metadata_root), action="watcher_rearmed"))
        return watcher

    monkeypatch.setattr(repo_agent_state, "_projection_watching_supported", lambda: True)
    monkeypatch.setattr(repo_agent_state, "_create_projection_watcher", create_watcher)
    original_identity = repo_agent_state._projection_file_identity
    observed = []

    def count_identity(path):
        observed.append(path)
        return original_identity(path)

    monkeypatch.setattr(repo_agent_state, "_projection_file_identity", count_identity)
    key = str(root.resolve(strict=False)).casefold()
    repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
    try:
        first = repo_agent_state._projection_generation_for_projection(root)
        assert len(observed) == 2
        assert repo_agent_state._projection_generation_for_projection(root) == first
        assert len(observed) == 2

        task_file.write_text('{"revision":200}', encoding="utf-8")
        watcher_events["watcher"].callback(SimpleNamespace(path=str(task_file), action="modified"))
        refreshed = repo_agent_state._projection_generation_for_projection(root)
        assert refreshed != first
        assert len(observed) == 4
    finally:
        state = repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
        if state is not None and state.watcher is not None:
            state.watcher.stop()


def test_scoped_task_pages_reuse_warm_projection_generation(tmp_path, monkeypatch):
    # This test measures reuse within one freshness window. Expiry is covered
    # independently by the silent-event-loss regression.
    monkeypatch.setattr(repo_agent_state, "_projection_cache_clock", lambda: 100.0)
    from types import SimpleNamespace

    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_tasks import TaskStore
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_tasks import build_project_task_record
    from tests.agent_fixture_support import bootstrap_project

    root = tmp_path / "repo"
    bootstrap_project(root, project_id="ccba5b9c-9a7a-4be6-b023-8392474e7e80")
    metadata = root / ".local-ai-hub"
    task_dir = metadata / "agent-os" / "tasks"
    task_dir.mkdir(parents=True)
    store = RepoKnowledgeStore(root)
    template = build_project_task_record(store, {
        "task_id": "task-0000",
        "status": "planned",
        "contract": {
            "goal": "Exercise warm projection reuse",
            "description": "Synthetic canonical task for bounded cache coverage",
            "acceptance_criteria": ["Task record validates"],
            "non_goals": [],
            "constraints": [],
            "risk_profile": "normal",
        },
        "checkpoint": {
            "phase": "verification",
            "next_action": "Read task page",
            "blockers": [],
            "affected_paths": ["src/local_ai_hub/agent_task_core.py"],
        },
    })
    for index in range(256):
        task_id = f"task-{index:04d}"
        record = dict(template)
        record["id"] = task_id
        record["payload"] = dict(template["payload"])
        record["payload"]["task_id"] = task_id
        (task_dir / f"task-{index:04d}.json").write_text(
            json.dumps(record, sort_keys=True), encoding="utf-8",
        )

    callbacks = {}

    class Watcher:
        def __init__(self, callback):
            self.callback = callback

        def stop(self):
            pass

    def create_watcher(_metadata_root, callback):
        watcher = Watcher(callback)
        callbacks["watcher"] = watcher
        callback(SimpleNamespace(path=str(_metadata_root), action="watcher_rearmed"))
        return watcher

    monkeypatch.setattr(repo_agent_state, "_projection_watching_supported", lambda: True)
    monkeypatch.setattr(repo_agent_state, "_create_projection_watcher", create_watcher)
    original_identity = repo_agent_state._projection_file_identity
    observed = []

    def count_identity(path):
        observed.append(path)
        return original_identity(path)

    monkeypatch.setattr(repo_agent_state, "_projection_file_identity", count_identity)
    key = str(root.resolve(strict=False)).casefold()
    repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
    try:
        tasks = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))
        first_page = tasks.list_tasks(repo_root=str(root), limit=1, offset=0, include_counts=False)
        assert len(first_page.tasks) == 1
        after_first_page = len(observed)
        assert after_first_page >= 1

        second_page = tasks.list_tasks(repo_root=str(root), limit=1, offset=1, include_counts=False)
        assert len(second_page.tasks) == 1
        assert len(observed) == after_first_page

        with ThreadPoolExecutor(4) as pool:
            concurrent_pages = list(pool.map(
                lambda offset: tasks.list_tasks(
                    repo_root=str(root), limit=1, offset=offset, include_counts=False,
                ),
                range(4),
            ))
        assert all(len(page.tasks) == 1 for page in concurrent_pages)
        assert len(observed) == after_first_page

        for offset in range(32):
            page = tasks.list_tasks(
                repo_root=str(root), limit=1, offset=offset, include_counts=False,
            )
            assert len(page.tasks) == 1
        assert len(observed) == after_first_page

        manifest = metadata / "project.json"
        manifest.write_text(manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        callbacks["watcher"].callback(SimpleNamespace(path=str(manifest), action="modified"))
        tasks.list_tasks(repo_root=str(root), limit=1, offset=0, include_counts=False)
        assert len(observed) > after_first_page
        after_edit_rescan = len(observed)

        callbacks["watcher"].callback(SimpleNamespace(path=str(metadata), action="watcher_error"))
        tasks.list_tasks(repo_root=str(root), limit=1, offset=1, include_counts=False)
        after_failed_watcher_scan = len(observed)
        assert after_failed_watcher_scan > after_edit_rescan
        tasks.list_tasks(repo_root=str(root), limit=1, offset=0, include_counts=False)
        assert len(observed) > after_failed_watcher_scan
        still_failed_scan = len(observed)

        callbacks["watcher"].callback(SimpleNamespace(path=str(metadata), action="watcher_rearmed"))
        tasks.list_tasks(repo_root=str(root), limit=1, offset=0, include_counts=False)
        after_rearm_scan = len(observed)
        assert after_rearm_scan > still_failed_scan
        tasks.list_tasks(repo_root=str(root), limit=1, offset=1, include_counts=False)
        assert len(observed) == after_rearm_scan

        callbacks["watcher"].callback(SimpleNamespace(path=str(metadata), action="rescan_required"))
        tasks.list_tasks(repo_root=str(root), limit=1, offset=0, include_counts=False)
        overflow_scan = len(observed)
        tasks.list_tasks(repo_root=str(root), limit=1, offset=1, include_counts=False)
        assert len(observed) > overflow_scan
        callbacks["watcher"].callback(SimpleNamespace(path=str(metadata), action="watcher_rearmed"))
        tasks.list_tasks(repo_root=str(root), limit=1, offset=0, include_counts=False)
        recovered_scan = len(observed)
        tasks.list_tasks(repo_root=str(root), limit=1, offset=1, include_counts=False)
        assert len(observed) == recovered_scan
    finally:
        state = repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
        if state is not None and state.watcher is not None:
            state.watcher.stop()


@pytest.mark.skipif(repo_agent_state.sys.platform != "win32", reason="Windows IOCP integration test")
def test_scoped_task_pages_invalidate_from_live_iocp_watcher(tmp_path, monkeypatch):
    from threading import Event

    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_tasks import TaskStore
    from tests.agent_fixture_support import bootstrap_project

    root = tmp_path / "repo"
    bootstrap_project(root, project_id="7f72fbd6-2a7c-4c8f-aad9-3cf8687acc60")
    metadata = root / ".local-ai-hub"
    (metadata / "agent-os" / "tasks").mkdir(parents=True)
    manifest = metadata / "project.json"

    event_received = Event()
    original_on_event = repo_agent_state._ProjectionGenerationWatch._on_event

    def observe_event(state, event):
        original_on_event(state, event)
        try:
            path = Path(event.path).resolve()
        except (AttributeError, OSError, ValueError):
            return
        if path == manifest.resolve() and event.action in {"modified", "created", "renamed"}:
            event_received.set()

    monkeypatch.setattr(repo_agent_state._ProjectionGenerationWatch, "_on_event", observe_event)
    original_identity = repo_agent_state._projection_file_identity
    observed = []

    def count_identity(path):
        observed.append(path)
        return original_identity(path)

    monkeypatch.setattr(repo_agent_state, "_projection_file_identity", count_identity)
    key = str(root.resolve(strict=False)).casefold()
    repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
    try:
        tasks = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))
        first_page = tasks.list_tasks(repo_root=str(root), limit=1, offset=0, include_counts=False)
        assert first_page.tasks == ()
        after_first_page = len(observed)
        assert after_first_page >= 1
        assert repo_agent_state._PROJECTION_WATCHERS[key].watcher is not None

        manifest.write_text(manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        assert event_received.wait(timeout=5), "live IOCP watcher did not deliver the project manifest edit"

        tasks.list_tasks(repo_root=str(root), limit=1, offset=1, include_counts=False)
        after_event_rescan = len(observed)
        assert after_event_rescan > after_first_page
        tasks.list_tasks(repo_root=str(root), limit=1, offset=0, include_counts=False)
        assert len(observed) == after_event_rescan
    finally:
        state = repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
        if state is not None and state.watcher is not None:
            state.watcher.stop()


def test_projection_watch_rescans_if_direct_edit_arrives_during_generation_scan(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root = tmp_path / "repo"
    metadata = root / ".local-ai-hub"
    task_dir = metadata / "agent-os" / "tasks"
    task_dir.mkdir(parents=True)
    manifest = metadata / "project.json"
    manifest.write_text("{}", encoding="utf-8")
    task_file = task_dir / "task.json"
    task_file.write_text('{"revision":1}', encoding="utf-8")

    callbacks = {}

    class Watcher:
        def __init__(self, callback):
            self.callback = callback

        def stop(self):
            pass

    def create_watcher(_metadata_root, callback):
        watcher = Watcher(callback)
        callbacks["watcher"] = watcher
        callback(SimpleNamespace(path=str(_metadata_root), action="watcher_rearmed"))
        return watcher

    monkeypatch.setattr(repo_agent_state, "_projection_watching_supported", lambda: True)
    monkeypatch.setattr(repo_agent_state, "_create_projection_watcher", create_watcher)
    original_identity = repo_agent_state._projection_file_identity
    observed = []
    changed = False

    def edit_during_scan(path):
        nonlocal changed
        identity = original_identity(path)
        observed.append(path)
        if path == manifest and not changed:
            changed = True
            task_file.write_text('{"revision":2}', encoding="utf-8")
            callbacks["watcher"].callback(SimpleNamespace(path=str(task_file), action="modified"))
        return identity

    monkeypatch.setattr(repo_agent_state, "_projection_file_identity", edit_during_scan)
    key = str(root.resolve(strict=False)).casefold()
    repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
    try:
        generation = repo_agent_state._projection_generation_for_projection(root)
        assert changed
        assert len(observed) == 4
        assert repo_agent_state._projection_generation_for_projection(root) == generation
        assert len(observed) == 4
    finally:
        state = repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
        if state is not None and state.watcher is not None:
            state.watcher.stop()


@pytest.mark.parametrize("observe_missing", [False, True])
def test_projection_watch_rebinds_after_metadata_directory_replacement(tmp_path, monkeypatch, observe_missing):
    from types import SimpleNamespace
    from local_ai_hub import repo_agent_state

    root = tmp_path / "repo"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    watchers = []

    class Watcher:
        def __init__(self, callback):
            self.callback = callback
            self.stopped = False

        def stop(self):
            self.stopped = True

    def create_watcher(path, callback):
        watcher = Watcher(callback)
        watchers.append(watcher)
        callback(SimpleNamespace(path=str(path), action="watcher_rearmed"))
        return watcher

    monkeypatch.setattr(repo_agent_state, "_projection_watching_supported", lambda: True)
    monkeypatch.setattr(repo_agent_state, "_create_projection_watcher", create_watcher)
    key = str(root.resolve(strict=False)).casefold()
    repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
    try:
        first = repo_agent_state._projection_generation_watch(root)
        assert first is not None
        metadata.rename(root / "old-metadata")
        if observe_missing:
            assert repo_agent_state._projection_generation_watch(root) is None
            assert watchers[0].stopped
            assert key not in repo_agent_state._PROJECTION_WATCHERS
        metadata.mkdir()
        second = repo_agent_state._projection_generation_watch(root)
        assert second is not None and second is not first
        assert len(watchers) == 2 and watchers[0].stopped
        scans = []
        def scan():
            scans.append(1)
            return ("generation", len(scans))
        assert second.get_generation(None, scan) == second.get_generation(None, scan)
        watchers[1].callback(SimpleNamespace(path=str(metadata / "project.json"), action="modified"))
        assert second.get_generation(None, scan) != ("generation", 1)
    finally:
        state = repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
        if state is not None and state.watcher is not None:
            state.watcher.stop()


def test_local_canonical_publication_invalidates_without_waiting_for_watcher(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.repo_plan.storage import RepoPlanStorage

    root = tmp_path / "repo"
    metadata = root / ".local-ai-hub"
    task_dir = metadata / "agent-os" / "tasks"
    task_dir.mkdir(parents=True)
    task = task_dir / "task.json"
    task.write_text('{"revision":1}', encoding="utf-8")

    class Watcher:
        def stop(self): pass

    def create_watcher(path, callback):
        callback(SimpleNamespace(path=str(path), action="watcher_rearmed"))
        return Watcher()

    monkeypatch.setattr(repo_agent_state, "_projection_watching_supported", lambda: True)
    monkeypatch.setattr(repo_agent_state, "_create_projection_watcher", create_watcher)
    key = str(root.resolve()).casefold()
    repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
    try:
        storage = RepoPlanStorage(root)
        original_write = storage._write_target_bytes
        during = []

        def write_with_concurrent_read(path, data):
            during.append(repo_agent_state._projection_generation_for_projection(root))
            original_write(path, data)

        monkeypatch.setattr(storage, "_write_target_bytes", write_with_concurrent_read)
        before = repo_agent_state._projection_generation_for_projection(root)
        storage._atomic_write_bytes(task, b'{"revision":2}')
        after = repo_agent_state._projection_generation_for_projection(root)
        assert during == [before]
        assert after != before
        assert repo_agent_state._projection_generation_for_projection(root) == after
    finally:
        state = repo_agent_state._PROJECTION_WATCHERS.pop(key, None)
        if state is not None and state.watcher is not None:
            state.watcher.stop()


def test_grouped_page_reads_share_only_the_next_read(monkeypatch):
    from threading import Event
    from local_ai_hub import http_scoped_tasks as pages

    waiting, joined = Event(), Event()
    calls = []

    class ObservedFuture(pages.Future):
        def exception(self):
            waiting.set()
            return super().exception()

        def result(self):
            joined.set()
            return super().result()

    monkeypatch.setattr(pages, "Future", ObservedFuture)

    def read():
        calls.append(len(calls))
        if len(calls) == 1:
            assert waiting.wait(5) and joined.wait(5)
        return {"version": len(calls)}

    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(lambda _: pages.grouped_task_page(("a",), read), range(3)))
    assert sorted(row["version"] for row in rows) == [1, 2, 2]
    assert pages.grouped_task_page(("a",), read)["version"] == 3
    assert ("a",) not in pages._pages
