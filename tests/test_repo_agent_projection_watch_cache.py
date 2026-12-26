import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub import repo_agent_state
from local_ai_hub.iocp_file_watcher import FileChangeEvent
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_tasks import build_project_task_record


def _create_project(root):
    metadata = root / ".local-ai-hub"
    task_dir = metadata / "agent-os" / "tasks"
    task_dir.mkdir(parents=True)
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)
    record_value = build_project_task_record(store, {
        "task_id": "task-projection",
        "status": "planned",
        "contract": {"goal": "Find the elephant", "acceptance_criteria": ["Search finds canonical tasks"]},
        "checkpoint": {"phase": "planned", "next_action": "search"},
    })
    record = task_dir / f"{record_value['id']}.json"
    record.write_text(json.dumps(record_value), encoding="utf-8")
    return record


def test_projection_scan_retries_for_bounded_watcher_startup_events():
    watcher = repo_agent_state._ProjectionGenerationWatch.__new__(repo_agent_state._ProjectionGenerationWatch)
    watcher.lock = Lock()
    watcher.scan_lock = Lock()
    watcher.version = 0
    watcher.cached_version = -1
    watcher.cached_at = float("-inf")
    watcher.checkout = None
    watcher.generation = None
    watcher.failed = True
    scans = []

    def scan():
        scans.append(len(scans))
        if len(scans) == 1:
            watcher._on_event(FileChangeEvent("", "watcher_rearmed", 0.0))
            watcher._on_event(FileChangeEvent("", "watcher_rearmed", 0.1))
        return ("stable",)

    assert watcher.get_generation(None, scan) == ("stable",)
    assert len(scans) == 2
    assert watcher.failed is False


def test_warm_task_pages_reuse_projection_scan_until_watcher_invalidation(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    record = _create_project(root)
    task_store = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))
    watcher_handles = []

    class FakeWatcher:
        def __init__(self, callback):
            self.callback = callback
            watcher_handles.append(self)
            # A real IOCP worker publishes this once its first read is armed.
            callback(FileChangeEvent(str(root / ".local-ai-hub"), "watcher_rearmed", 0.0))

        def stop(self):
            pass

    monkeypatch.setattr(repo_agent_state, "_projection_watching_supported", lambda: True)
    monkeypatch.setattr(
        repo_agent_state,
        "_create_projection_watcher",
        lambda _root, callback: FakeWatcher(callback),
    )

    original_identity = repo_agent_state._projection_file_identity
    identities = []

    def count_identity(path):
        identities.append(path)
        return original_identity(path)

    monkeypatch.setattr(repo_agent_state, "_projection_file_identity", count_identity)
    first_page = task_store.list_tasks(repo_root=str(root), limit=1, offset=0)
    assert [task.task_id for task in first_page.tasks] == ["task-projection"]
    initial_identity_calls = len(identities)
    canonical_file_count = 2  # project.json plus one Agent OS task record
    assert initial_identity_calls >= canonical_file_count
    assert [task.task_id for task in task_store.list_tasks(repo_root=str(root), limit=1, offset=1).tasks] == []
    assert [task.task_id for task in task_store.list_tasks(repo_root=str(root), limit=1, offset=0).tasks] == [
        "task-projection"
    ]
    assert len(identities) == initial_identity_calls
    assert len(watcher_handles) == 1

    record.write_text(record.read_text(encoding="utf-8") + " ", encoding="utf-8")
    watcher_handles[0].callback(FileChangeEvent(str(record), "modified", 1.0))
    updated = json.loads(record.read_text(encoding="utf-8"))
    updated["payload"]["contract"]["goal"] = "Find the giraffe"
    record.write_text(json.dumps(updated), encoding="utf-8")
    watcher_handles[0].callback(FileChangeEvent(str(record), "modified", 1.1))
    assert [task.task_id for task in task_store.list_tasks(repo_root=str(root), query="giraffe").tasks] == [
        "task-projection"
    ]
    after_edit_identity_calls = len(identities)
    assert after_edit_identity_calls > initial_identity_calls
    assert (after_edit_identity_calls - initial_identity_calls) % canonical_file_count == 0

    barrier = Barrier(8)

    def warm_page(_):
        barrier.wait(timeout=10)
        return task_store.list_tasks(repo_root=str(root), limit=1, offset=0)

    with ThreadPoolExecutor(max_workers=8) as pool:
        warm_pages = list(pool.map(warm_page, range(8)))
    assert all([task.task_id for task in page.tasks] == ["task-projection"] for page in warm_pages)
    assert len(identities) == after_edit_identity_calls

    watcher_handles[0].callback(FileChangeEvent(str(root / ".local-ai-hub"), "rescan_required", 2.0))
    assert task_store.list_tasks(repo_root=str(root), limit=1, offset=0).tasks
    after_overflow_identity_calls = len(identities)
    assert after_overflow_identity_calls == after_edit_identity_calls + canonical_file_count

    watcher_handles[0].callback(FileChangeEvent(str(root / ".local-ai-hub"), "watcher_error", 3.0))
    task_store.list_tasks(repo_root=str(root), limit=1, offset=0)
    task_store.list_tasks(repo_root=str(root), limit=1, offset=0)
    assert len(identities) == after_overflow_identity_calls + canonical_file_count * 2


def test_replaced_metadata_root_fails_closed_to_current_canonical_records(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    _create_project(root)
    watcher_handles = []

    class FakeWatcher:
        def __init__(self, callback):
            self.callback = callback
            watcher_handles.append(self)

        def stop(self):
            pass

    monkeypatch.setattr(repo_agent_state, "_PROJECTION_WATCHERS", {})
    monkeypatch.setattr(repo_agent_state, "_projection_watching_supported", lambda: True)
    monkeypatch.setattr(
        repo_agent_state,
        "_create_projection_watcher",
        lambda _root, callback: FakeWatcher(callback),
    )
    task_store = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))
    assert [task.task_id for task in task_store.list_tasks(repo_root=str(root)).tasks] == [
        "task-projection"
    ]
    assert len(watcher_handles) == 1

    metadata = root / ".local-ai-hub"
    metadata.rename(root / "replaced-metadata")
    record = _create_project(root)
    updated = json.loads(record.read_text(encoding="utf-8"))
    updated["payload"]["contract"]["goal"] = "Find the giraffe"
    record.write_text(json.dumps(updated), encoding="utf-8")

    assert [
        task.task_id
        for task in task_store.list_tasks(repo_root=str(root), query="giraffe").tasks
    ] == ["task-projection"]
    state = repo_agent_state._projection_generation_watch(root)
    assert state is not None
    assert state.watcher is watcher_handles[0]
    assert state.failed


@pytest.mark.parametrize("watcher_mode", ["unsupported", "capacity"])
def test_unsupported_or_full_watcher_cache_falls_back_to_complete_scan(
    tmp_path, monkeypatch, watcher_mode
):
    root = tmp_path / "repo"
    record = _create_project(root)
    monkeypatch.setattr(
        repo_agent_state,
        "_projection_watching_supported",
        lambda: watcher_mode == "capacity",
    )
    if watcher_mode == "capacity":
        monkeypatch.setattr(
            repo_agent_state,
            "_PROJECTION_WATCHERS",
            {
                f"reserved-root-{index}": object()
                for index in range(repo_agent_state._MAX_PROJECTION_WATCHERS)
            },
        )

    original_identity = repo_agent_state._projection_file_identity
    identities = []

    def count_identity(path):
        identities.append(path)
        return original_identity(path)

    monkeypatch.setattr(repo_agent_state, "_projection_file_identity", count_identity)
    first_generation = repo_agent_state._projection_generation_for_projection(root)
    record.write_text(record.read_text(encoding="utf-8") + " ", encoding="utf-8")
    second_generation = repo_agent_state._projection_generation_for_projection(root)

    canonical_file_count = 2  # project.json plus one Agent OS task record
    assert first_generation != second_generation
    assert len(identities) == canonical_file_count * 2


@pytest.mark.skipif(sys.platform != "win32", reason="native projection invalidation requires Windows IOCP")
def test_task_list_reconciles_direct_json_edit_from_live_iocp_event(tmp_path):
    root = tmp_path / "repo"
    record = _create_project(root)
    task_store = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))

    assert [task.task_id for task in task_store.list_tasks(repo_root=str(root)).tasks] == ["task-projection"]
    watcher = repo_agent_state._projection_generation_watch(root)
    assert watcher is not None and watcher.watcher is not None
    initial_version = watcher.version

    updated = json.loads(record.read_text(encoding="utf-8"))
    updated["payload"]["contract"]["goal"] = "Find the giraffe"
    record.write_text(json.dumps(updated), encoding="utf-8")
    deadline = time.monotonic() + 3.0
    while watcher.version == initial_version and time.monotonic() < deadline:
        time.sleep(0.01)

    assert watcher.version > initial_version
    assert [task.task_id for task in task_store.list_tasks(repo_root=str(root), query="giraffe").tasks] == [
        "task-projection"
    ]
