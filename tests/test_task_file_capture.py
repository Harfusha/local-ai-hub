from pathlib import Path

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import TaskCheckpoint, TaskStore
from local_ai_hub.evidence import MAX_SOURCE_BYTES
from tests.agent_fixture_support import bootstrap_project, task_contract


def _store(tmp_path: Path):
    root = tmp_path / "repo"
    project_id = bootstrap_project(root)
    store = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))
    task = store.create(task_contract("capture confined files"), ScopeContext(repository_id=project_id),
                        task_id="capture-task", repo_root=str(root))
    return root, store, task


def test_checkpoint_capture_uses_repository_relative_paths_from_another_cwd(tmp_path, monkeypatch):
    root, store, task = _store(tmp_path)
    (root / "module.py").write_text("source = 1\n", encoding="utf-8", newline="\n")
    (tmp_path / "module.py").write_text("unrelated = 2\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    saved = store.checkpoint(task.task_id, TaskCheckpoint(affected_paths=("module.py", "missing.py")),
                             capture_files=True)

    assert saved.checkpoint.state_data["file_snapshots"] == {
        str(root / "module.py"): "source = 1\n", str(root / "missing.py"): None,
    }


@pytest.mark.parametrize("invalid", ["outside", "binary", "oversized", "aggregate", "too_many"])
def test_invalid_file_capture_fails_before_checkpoint_persistence(tmp_path, invalid):
    root, store, task = _store(tmp_path)
    target = root / "module.py"
    paths = ("module.py",)
    if invalid == "outside":
        target = tmp_path / "private.py"
        target.write_text("private = 1\n", encoding="utf-8")
        paths = (str(target),)
    elif invalid == "binary":
        target.write_bytes(b"\xff\x00")
    elif invalid == "oversized":
        target.write_bytes(b"a" * (MAX_SOURCE_BYTES + 1))
    elif invalid == "aggregate":
        target.write_bytes(b"a" * (MAX_SOURCE_BYTES // 2 + 1))
        (root / "second.py").write_bytes(b"b" * (MAX_SOURCE_BYTES // 2 + 1))
        paths = ("module.py", "second.py")
    else:
        paths = tuple(f"missing_{index}.py" for index in range(129))
    before = store.state_store.events(f"task:{task.task_id}")

    with pytest.raises(ValueError):
        store.checkpoint(task.task_id, TaskCheckpoint(affected_paths=paths), capture_files=True)

    assert store.state_store.events(f"task:{task.task_id}") == before
    assert "file_snapshots" not in store.get(task.task_id).checkpoint.state_data


def test_checkpoint_capture_rejects_link_to_external_file(tmp_path):
    root, store, task = _store(tmp_path)
    external = tmp_path / "private.txt"
    external.write_text("private data", encoding="utf-8")
    try:
        (root / "linked.py").symlink_to(external)
    except (OSError, NotImplementedError):
        pytest.skip("Host cannot create symlinks")

    with pytest.raises(ValueError, match="link"):
        store.checkpoint(task.task_id, TaskCheckpoint(affected_paths=("linked.py",)), capture_files=True)

    assert external.read_text(encoding="utf-8") == "private data"
    assert "file_snapshots" not in store.get(task.task_id).checkpoint.state_data


@pytest.mark.parametrize("name", [".git/HEAD", ".local-ai-hub/project.json", "nested/.git/config"])
@pytest.mark.parametrize("existing_snapshot", [False, True])
def test_checkpoint_capture_rejects_repository_control_files_before_read(tmp_path, monkeypatch, name, existing_snapshot):
    root, store, task = _store(tmp_path)
    before = store.state_store.events(f"task:{task.task_id}")
    checkpoint = TaskCheckpoint(
        affected_paths=(name,),
        state_data={"file_snapshots": {str(root / name): "untrusted control data"}} if existing_snapshot else {},
    )
    monkeypatch.setattr("local_ai_hub.repo_plan.host_hooks.read_bytes", lambda *_args, **_kwargs: pytest.fail("control file read"))
    with pytest.raises(ValueError, match="control files"):
        store.checkpoint(task.task_id, checkpoint, capture_files=True)
    assert store.state_store.events(f"task:{task.task_id}") == before
