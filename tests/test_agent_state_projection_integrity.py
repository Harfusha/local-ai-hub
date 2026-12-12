from __future__ import annotations

import json
import inspect
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock, current_thread
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.repo_agent_state import (
    ensure_agent_os_layout,
    ensure_agent_state_projection_current,
    rebuild_agent_state_projection,
)
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_incidents import build_project_incident_record
from local_ai_hub.repo_project_memory import build_project_memory_record
from local_ai_hub.repo_project_tasks import build_project_task_record


def _init_git_checkout(root: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(root), *args], check=True, capture_output=True,
            text=True, timeout=15,
        )

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("add", "-A")
    git("commit", "-q", "-m", "initial")


def _advance_knowledge_epoch(root: Path) -> None:
    fence = root / ".local-ai-hub" / "local" / "intents" / "knowledge-batch-fence.json"
    fence.parent.mkdir(parents=True, exist_ok=True)
    fence.write_text(json.dumps({
        "state": "idle", "epoch": "a" * 32, "operation_digest": "b" * 64,
    }), encoding="utf-8")


@pytest.fixture
def canonical_project(tmp_path: Path) -> tuple[Path, Path, dict[str, Path]]:
    root = tmp_path / "repo"
    hub = root / ".local-ai-hub"
    hub.mkdir(parents=True)
    (hub / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(root)
    store = RepoKnowledgeStore(root)
    records = {
        "tasks": build_project_task_record(store, {
            "task_id": "task-projection", "status": "planned",
            "contract": {"goal": "Find the elephant", "acceptance_criteria": ["Search finds canonical tasks"]},
            "checkpoint": {"phase": "planned", "next_action": "search"},
        }),
        "memory": build_project_memory_record(store, {
            "record_id": "mem-projection", "kind": "fact", "scope": "project",
            "key": "architecture", "value": "Git stores durable state",
        }),
        "incidents": build_project_incident_record(store, {
            "incident_id": "inc-projection", "operation_class": "agent",
            "error_class": "TimeoutError", "signature_hash": "0123456789abcdef",
            "resolved": False,
        }),
    }
    paths = {}
    for kind, record in records.items():
        path = hub / "agent-os" / kind / f"{record['id']}.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        paths[kind] = path
    return root, tmp_path / "state", paths


def _projection_rows(state: Path) -> dict[str, list]:
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        return {
            table: con.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("agent_tasks_projection", "agent_memory_records", "agent_incidents")
        }


def test_ensure_projection_reuses_fresh_checkout_preflight_on_rebuild(canonical_project, monkeypatch):
    from local_ai_hub import repo_agent_state, repo_knowledge

    root, state, _ = canonical_project
    _init_git_checkout(root)
    original_probe = repo_knowledge._git_checkout_generation
    probes = []

    def count_probe(path):
        probes.append(Path(path))
        return original_probe(path)

    monkeypatch.setattr(repo_knowledge, "_git_checkout_generation", count_probe)
    monkeypatch.setattr(repo_agent_state, "_git_checkout_generation", count_probe)

    result = ensure_agent_state_projection_current(root, state)

    assert result["success"] is True, result
    assert result["rebuilt"] == {"tasks": 1, "memory": 1, "incidents": 1}
    # One store pin, one current projection generation, one task source
    # snapshot, and the final pre-commit generation fence.
    assert len(probes) == 4
    assert all(path == root.resolve() for path in probes)
    assert inspect.signature(rebuild_agent_state_projection).parameters.keys() == {"repo_root", "state_dir"}
    assert inspect.signature(ensure_agent_state_projection_current).parameters.keys() == {"repo_root", "state_dir"}


def test_projection_rebuild_rejects_malformed_preflight_before_creating_database(canonical_project):
    from local_ai_hub import repo_agent_state

    root, state, _ = canonical_project
    _init_git_checkout(root)
    store = RepoKnowledgeStore(root)
    generation = repo_agent_state._projection_generation(root)
    malformed = (*generation[:4], "other-branch", *generation[5:])

    result = repo_agent_state._rebuild_agent_state_projection(
        root, state, preflight=(malformed, store, store.read_epoch()),
    )

    assert result == {"success": False, "error": "Projection rebuild preflight identity is invalid"}
    assert not (state / "agent_state.sqlite").exists()


@pytest.mark.parametrize("phase", ["between_ensure_and_rebuild", "during_commit"])
@pytest.mark.parametrize("changed", ["checkout", "epoch"])
def test_projection_rebuild_rejects_checkout_or_epoch_change_at_each_boundary(
    canonical_project, monkeypatch, phase, changed,
):
    from local_ai_hub import repo_agent_state

    root, state, _ = canonical_project
    _init_git_checkout(root)

    def mutate():
        if changed == "epoch":
            _advance_knowledge_epoch(root)
        else:
            subprocess.run(
                ["git", "-C", str(root), "symbolic-ref", "HEAD", "refs/heads/other"],
                check=True, capture_output=True, timeout=15,
            )

    if changed == "checkout":
        subprocess.run(
            ["git", "-C", str(root), "branch", "other"],
            check=True, capture_output=True, timeout=15,
        )

    if phase == "between_ensure_and_rebuild":
        original_rebuild = repo_agent_state._rebuild_agent_state_projection

        def mutate_before_rebuild(repo_root, state_dir, *, preflight):
            mutate()
            return original_rebuild(repo_root, state_dir, preflight=preflight)

        monkeypatch.setattr(repo_agent_state, "_rebuild_agent_state_projection", mutate_before_rebuild)
    else:
        from local_ai_hub.agent_tasks import TaskStore

        original_backfill = TaskStore._backfill_task_search_index

        def mutate_during_backfill(cls, con):
            result = original_backfill(con)
            mutate()
            return result

        monkeypatch.setattr(TaskStore, "_backfill_task_search_index", classmethod(mutate_during_backfill))

    result = ensure_agent_state_projection_current(root, state)

    assert result["success"] is False, result
    if changed == "checkout":
        assert "Git checkout changed during projection rebuild" in result["error"]
    else:
        assert "Knowledge publication changed during read" in result["error"]
    db = state / "agent_state.sqlite"
    if db.is_file():
        with closing(sqlite3.connect(db)) as con:
            row = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='agent_project_projection_snapshots'"
            ).fetchone()
            if row:
                assert con.execute(
                    "SELECT generation FROM agent_project_projection_snapshots WHERE repo_root=?",
                    (str(root.resolve()),),
                ).fetchone() is None


def test_concurrent_projection_cache_checks_keep_preflight_call_local(canonical_project, monkeypatch):
    from local_ai_hub import repo_agent_state, repo_knowledge

    root, state, _ = canonical_project
    _init_git_checkout(root)
    assert rebuild_agent_state_projection(root, state)["success"]
    original_probe = repo_knowledge._git_checkout_generation
    pinned_identity = original_probe(root)
    barrier = Barrier(2)
    lock = Lock()
    calls_by_thread = {}

    def concurrent_probe(path):
        name = current_thread().name
        with lock:
            call_number = calls_by_thread.get(name, 0) + 1
            calls_by_thread[name] = call_number
        if call_number == 1:
            barrier.wait(timeout=5)
        return pinned_identity

    monkeypatch.setattr(repo_knowledge, "_git_checkout_generation", concurrent_probe)
    monkeypatch.setattr(repo_agent_state, "_git_checkout_generation", concurrent_probe)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(ensure_agent_state_projection_current, root, state) for _ in range(2)]
        results = [future.result(timeout=15) for future in futures]

    assert all(result["success"] is True and result["rebuilt"] is False for result in results)
    # Read-only stores skip their own Git pin; each cache check still needs its own generation snapshot.
    assert sorted(calls_by_thread.values()) == [1, 1]


@pytest.mark.parametrize("kind", ["tasks", "memory", "incidents"])
@pytest.mark.parametrize("damage", ["invalid_json", "wrong_project"])
def test_invalid_canonical_record_preserves_complete_previous_projection(canonical_project, kind, damage):
    root, state, paths = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    previous = _projection_rows(state)
    if damage == "invalid_json":
        paths[kind].write_text("<<<<<<< HEAD\n", encoding="utf-8")
    else:
        record = json.loads(paths[kind].read_text(encoding="utf-8"))
        record["project_id"] = "62a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
        paths[kind].write_text(json.dumps(record), encoding="utf-8")

    for _ in range(2):
        result = ensure_agent_state_projection_current(root, state)
        assert result["success"] is False, result
        assert paths[kind].relative_to(root).as_posix() in result["error"]
        assert _projection_rows(state) == previous


def test_projection_refresh_preserves_divergent_memory_owned_by_same_project(canonical_project):
    root, state, paths = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    project_id = json.loads((root / ".local-ai-hub" / "project.json").read_text(encoding="utf-8"))["project_id"]
    provenance = json.dumps({"_agent_project_scope": {
        "version": 2, "repo_root": str(root.resolve()), "project_id": project_id,
    }})
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        con.execute(
            "DELETE FROM agent_project_projection_records WHERE repo_root=? AND record_kind='memory'",
            (str(root.resolve()),),
        )
        con.execute(
            "UPDATE agent_memory_records SET value=?, provenance=? WHERE record_id='mem-projection'",
            (json.dumps("runtime value"), provenance),
        )
        con.commit()

    result = ensure_agent_state_projection_current(root, state)

    assert result["success"] is True, result
    assert result["preserved_runtime_memories"] == ["mem-projection"]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert con.execute(
            "SELECT value FROM agent_memory_records WHERE record_id='mem-projection'"
        ).fetchone() == (json.dumps("runtime value"),)

    assert ensure_agent_state_projection_current(root, state)["rebuilt"] is False
    record = json.loads(paths["memory"].read_text(encoding="utf-8"))
    record["payload"]["value"] = "updated canonical value"
    paths["memory"].write_text(json.dumps(record), encoding="utf-8")
    updated = ensure_agent_state_projection_current(root, state)
    assert updated["success"] is True, updated
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert con.execute(
            "SELECT value FROM agent_memory_records WHERE record_id='mem-projection'"
        ).fetchone() == (json.dumps("updated canonical value", ensure_ascii=False, separators=(", ", ": ")),)


def test_fresh_projection_refresh_creates_missing_state_directory(canonical_project):
    root, state, _ = canonical_project
    assert not state.exists()
    result = ensure_agent_state_projection_current(root, state)
    assert result["success"] is True, result
    assert result["rebuilt"] == {"tasks": 1, "memory": 1, "incidents": 1}


def test_standalone_projection_rebuild_initializes_task_search_dependencies(canonical_project):
    root, state, _ = canonical_project
    result = subprocess.run(
        [sys.executable, "-c", "import json, sys; "
         "from local_ai_hub.repo_agent_state import rebuild_agent_state_projection; "
         "print(json.dumps(rebuild_agent_state_projection(sys.argv[1], sys.argv[2])))", str(root), str(state)],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
        text=True, capture_output=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["rebuilt"] == {"tasks": 1, "memory": 1, "incidents": 1}


@pytest.mark.parametrize("damage", ["missing_database", "missing_task", "missing_memory", "missing_incident"])
def test_projection_cache_cannot_hide_missing_runtime_rows(canonical_project, damage):
    root, state, _ = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    assert ensure_agent_state_projection_current(root, state)["rebuilt"] is False
    if damage == "missing_database":
        (state / "agent_state.sqlite").unlink()
    else:
        table = {
            "missing_task": "agent_tasks_projection",
            "missing_memory": "agent_memory_records",
            "missing_incident": "agent_incidents",
        }[damage]
        with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
            con.execute(f"DELETE FROM {table}")
            con.commit()
    result = ensure_agent_state_projection_current(root, state)
    assert result["success"] is True, result
    assert result["rebuilt"] == {"tasks": 1, "memory": 1, "incidents": 1}
    assert all(len(rows) == 1 for rows in _projection_rows(state).values())


def test_projection_refresh_keeps_search_current_in_existing_task_store(canonical_project):
    root, state, paths = canonical_project
    tasks = TaskStore(AgentStateStore(state / "agent_state.sqlite"))
    assert [task.task_id for task in tasks.list_tasks(repo_root=str(root), query="elephant").tasks] == [
        "task-projection"
    ]
    record = json.loads(paths["tasks"].read_text(encoding="utf-8"))
    record["payload"]["contract"]["goal"] = "Find the giraffe"
    paths["tasks"].write_text(json.dumps(record), encoding="utf-8")
    assert [task.task_id for task in tasks.list_tasks(repo_root=str(root), query="giraffe").tasks] == [
        "task-projection"
    ]
    assert tasks.list_tasks(repo_root=str(root), query="elephant").tasks == ()


def test_projection_relocation_refreshes_canonical_task_context(canonical_project, tmp_path):
    import shutil

    from local_ai_hub.project_identity import worktree_scope_id

    root, state, _ = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    relocated = tmp_path / "moved-repo"
    shutil.copytree(root, relocated)
    assert rebuild_agent_state_projection(relocated, state)["success"]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        context = json.loads(con.execute("SELECT context FROM agent_tasks_projection").fetchone()[0])
    assert context["worktree_id"] == worktree_scope_id(relocated)


@pytest.mark.parametrize("refresh", [rebuild_agent_state_projection, ensure_agent_state_projection_current])
@pytest.mark.parametrize("invalid_scope", [False, True])
def test_failed_projection_never_becomes_a_cached_complete_result(canonical_project, refresh, invalid_scope):
    root, state, _ = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con, con:
        checkpoint = json.loads(con.execute("SELECT checkpoint FROM agent_tasks_projection").fetchone()[0])
        if invalid_scope:
            checkpoint["state_data"]["_agent_task_scope"]["version"] = 3
            con.execute(
                "UPDATE agent_tasks_projection SET owner='runtime-agent', checkpoint=?",
                (json.dumps(checkpoint),),
            )
        else:
            con.execute("UPDATE agent_tasks_projection SET owner='runtime-agent'")
        con.execute("DELETE FROM agent_project_projection_records WHERE record_kind='task'")
    previous = _projection_rows(state)
    result = refresh(root, state)
    assert result["success"] is False, result
    assert "live runtime state" in result["error"]
    again = ensure_agent_state_projection_current(root, state)
    assert again["success"] is False, again
    assert "live runtime state" in again["error"]
    assert _projection_rows(state) == previous
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        con.execute("DELETE FROM agent_tasks_projection")
        con.commit()
    repaired = ensure_agent_state_projection_current(root, state)
    assert repaired["success"] is True, repaired
    assert repaired["rebuilt"]["tasks"] == 1


def test_retained_runtime_task_is_not_cached_as_complete_projection(canonical_project):
    import shutil

    root, state, _ = canonical_project
    other_checkout = root.parent / "other-checkout"
    shutil.copytree(root, other_checkout)
    assert rebuild_agent_state_projection(other_checkout, state)["success"]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con, con:
        con.execute("UPDATE agent_tasks_projection SET owner='runtime-agent'")
    previous = _projection_rows(state)["agent_tasks_projection"]

    first = ensure_agent_state_projection_current(root, state)
    assert first["success"] and first["retained_runtime_tasks"] == 1
    assert _projection_rows(state)["agent_tasks_projection"] == previous

    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con, con:
        con.execute("DELETE FROM agent_tasks_projection")
    repaired = ensure_agent_state_projection_current(root, state)
    assert repaired["success"], repaired
    assert repaired["rebuilt"]["tasks"] == 1


@pytest.mark.parametrize("cached", [False, True])
def test_projection_reads_reject_an_unfinished_publication(canonical_project, cached):
    root, state, _ = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    previous = _projection_rows(state)
    store = RepoKnowledgeStore(root)
    store.storage._ensure_intents_dir()
    with store.storage._lock_storage():
        store.storage._begin_knowledge_batch("unfinished-publication")
    refresh = ensure_agent_state_projection_current if cached else rebuild_agent_state_projection
    result = refresh(root, state)
    assert result["success"] is False, result
    assert "publication pending" in result["error"]
    assert _projection_rows(state) == previous


def test_memory_metadata_edit_reconciles_existing_and_fresh_projections(canonical_project):
    root, state, paths = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    record = json.loads(paths["memory"].read_text(encoding="utf-8"))
    record["payload"].update({
        "created_at": 100.25, "updated_at": 200.5, "expires_at": 900.75,
        "contradicts_record_id": "mem-old-assumption", "supersedes_record_id": "mem-old-rule",
    })
    paths["memory"].write_text(json.dumps(record), encoding="utf-8")
    assert ensure_agent_state_projection_current(root, state)["success"]
    fresh_state = state.parent / "fresh-state"
    assert rebuild_agent_state_projection(root, fresh_state)["success"]
    for location in (state, fresh_state):
        with closing(sqlite3.connect(location / "agent_state.sqlite")) as con:
            assert con.execute(
                """SELECT created_at, updated_at, expires_at, contradicts_record_id, supersedes_record_id
                   FROM agent_memory_records WHERE record_id='mem-projection'"""
            ).fetchone() == (100.25, 200.5, 900.75, "mem-old-assumption", "mem-old-rule")
