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
from local_ai_hub.agent_memory import MemoryStore
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.repo_agent_state import (
    _ensure_projection_schema,
    ensure_agent_os_layout,
    ensure_agent_state_projection_current,
    rebuild_agent_state_projection,
)
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_incidents import build_project_incident_record
from local_ai_hub.repo_project_memory import build_project_memory_record
from local_ai_hub.repo_project_tasks import build_project_task_record


def test_projection_schema_publishes_complete_memory_group(tmp_path: Path) -> None:
    db = tmp_path / "agent_state.sqlite"
    with closing(sqlite3.connect(db)) as con:
        _ensure_projection_schema(con)
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"agent_memory_records", "agent_entity_relations"} <= tables
    MemoryStore(AgentStateStore(db))


def test_projection_schema_rolls_back_on_failure(tmp_path: Path) -> None:
    with closing(sqlite3.connect(tmp_path / "agent_state.sqlite")) as con:
        def deny_relation(action, name, *_):
            if action == sqlite3.SQLITE_CREATE_TABLE and name == "agent_entity_relations":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        con.set_authorizer(deny_relation)
        with pytest.raises(sqlite3.DatabaseError):
            _ensure_projection_schema(con)
        con.set_authorizer(None)
        assert not con.in_transaction
        assert con.execute("SELECT name FROM sqlite_master WHERE name='agent_memory_records'").fetchone() is None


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
    # Routine tasks do not require a source snapshot.
    # One initial observation. The unchanged metadata sentinel makes the
    # independent final generation fence a local read instead of another Git process.
    assert len(probes) == 1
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


def test_projection_generation_caches_git_probe_but_rechecks_record_identity(canonical_project, monkeypatch):
    from local_ai_hub import repo_agent_state

    root, _, paths = canonical_project
    _init_git_checkout(root)
    original = repo_agent_state._git_checkout_generation
    probes = []

    def count_probe(path):
        probes.append(Path(path))
        return original(path)

    monkeypatch.setattr(repo_agent_state, "_git_checkout_generation", count_probe)
    first = repo_agent_state._projection_generation(root)
    second = repo_agent_state._projection_generation(root)
    assert first == second
    assert len(probes) == 1

    task_path = paths["tasks"]
    task_path.write_text(task_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    changed_record = repo_agent_state._projection_generation(root)
    assert changed_record != second
    assert len(probes) == 1

    subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "--allow-empty", "-q", "-m", "advance-ref"],
        check=True, capture_output=True, timeout=15,
    )
    changed_ref = repo_agent_state._projection_generation(root)
    assert changed_ref != changed_record
    assert len(probes) == 2

    subprocess.run(
        ["git", "-C", str(root), "pack-refs", "--all"],
        check=True, capture_output=True, timeout=15,
    )
    packed_ref = repo_agent_state._projection_generation(root)
    assert packed_ref == changed_ref
    assert len(probes) == 3


def test_concurrent_projection_generation_shares_git_probe(canonical_project, monkeypatch):
    from local_ai_hub import repo_agent_state

    root, _, _ = canonical_project
    _init_git_checkout(root)
    original = repo_agent_state._git_checkout_generation
    probes = []

    def count_probe(path):
        probes.append(Path(path))
        return original(path)

    monkeypatch.setattr(repo_agent_state, "_git_checkout_generation", count_probe)
    with ThreadPoolExecutor(max_workers=8) as pool:
        generations = list(pool.map(lambda _: repo_agent_state._projection_generation(root), range(16)))
    assert all(generation == generations[0] for generation in generations)
    assert len(probes) == 1


def test_projection_generation_reprobes_when_tip_commit_object_disappears(canonical_project, monkeypatch):
    from local_ai_hub import repo_agent_state
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError

    root, _, _ = canonical_project
    _init_git_checkout(root)
    original = repo_agent_state._git_checkout_generation
    probes = []

    def count_probe(path):
        probes.append(Path(path))
        return original(path)

    monkeypatch.setattr(repo_agent_state, "_git_checkout_generation", count_probe)
    assert repo_agent_state._projection_generation(root)
    commit = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True, timeout=15,
    ).stdout.strip()
    objects = root / ".git" / "objects"
    loose_object = objects / commit[:2] / commit[2:]
    if not loose_object.is_file():
        # Git may pack a tiny fixture immediately after commit. Unpack only
        # this disposable fixture object so the test exercises disappearance.
        subprocess.run(
            ["git", "-C", str(root), "unpack-objects"],
            input=subprocess.run(
                ["git", "-C", str(root), "pack-objects", "--stdout", "--revs"],
                input=f"{commit}\n", check=True, capture_output=True, timeout=15,
            ).stdout,
            check=True, capture_output=True, timeout=15,
        )
    pack_dir = objects / "pack"
    for pack_index in sorted(pack_dir.glob("*.idx")):
        verified = subprocess.run(
            ["git", "-C", str(root), "verify-pack", "-v", str(pack_index)],
            check=True, capture_output=True, text=True, timeout=15,
        ).stdout.splitlines()
        if not any(line.split(" ", 1)[0] == commit for line in verified):
            continue
        for packed_file in (pack_index.with_suffix(".pack"), pack_index):
            if packed_file.is_file():
                os.chmod(packed_file, 0o666)
                packed_file.unlink()
    assert loose_object.is_file()
    # Windows marks Git object files read-only; clear that bit before removing
    # the fixture object so the test reaches its missing-object assertion.
    os.chmod(loose_object, 0o666)
    loose_object.unlink()
    missing = subprocess.run(
        ["git", "-C", str(root), "cat-file", "-e", f"{commit}^{{commit}}"],
        capture_output=True, timeout=15,
    )
    assert missing.returncode != 0

    with pytest.raises(RepoPlanValidationError, match="Cannot verify repository checkout generation"):
        repo_agent_state._projection_generation(root)
    assert len(probes) == 2


def test_projection_generation_bypasses_cache_for_per_worktree_config(canonical_project, monkeypatch):
    from local_ai_hub import repo_agent_state

    root, _, _ = canonical_project
    _init_git_checkout(root)
    subprocess.run(
        ["git", "-C", str(root), "config", "extensions.worktreeConfig", "true"],
        check=True, capture_output=True, timeout=15,
    )
    subprocess.run(
        ["git", "-C", str(root), "config", "--worktree", "core.worktree", str(root)],
        check=True, capture_output=True, timeout=15,
    )
    original = repo_agent_state._git_checkout_generation
    probes = []

    def count_probe(path):
        probes.append(Path(path))
        return original(path)

    monkeypatch.setattr(repo_agent_state, "_git_checkout_generation", count_probe)
    first = repo_agent_state._projection_generation(root)
    second = repo_agent_state._projection_generation(root)
    assert first == second
    assert len(probes) == 2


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

        def mutate_during_backfill(cls, con, **kwargs):
            result = original_backfill(con, **kwargs)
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


def test_concurrent_projection_cache_checks_share_stable_git_preflight(canonical_project, monkeypatch):
    from local_ai_hub import repo_agent_state, repo_knowledge

    root, state, _ = canonical_project
    _init_git_checkout(root)
    assert rebuild_agent_state_projection(root, state)["success"]
    original_probe = repo_knowledge._git_checkout_generation
    pinned_identity = original_probe(root)
    lock = Lock()
    calls_by_thread = {}

    def concurrent_probe(path):
        name = current_thread().name
        with lock:
            call_number = calls_by_thread.get(name, 0) + 1
            calls_by_thread[name] = call_number
        return pinned_identity

    monkeypatch.setattr(repo_knowledge, "_git_checkout_generation", concurrent_probe)
    monkeypatch.setattr(repo_agent_state, "_git_checkout_generation", concurrent_probe)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(ensure_agent_state_projection_current, root, state) for _ in range(2)]
        results = [future.result(timeout=15) for future in futures]

    assert all(result["success"] is True and result["rebuilt"] is False for result in results)
    # Stable Git metadata coalesces the probe while canonical records and DB
    # snapshots remain independently checked by each request.
    assert sum(calls_by_thread.values()) == 1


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


def test_guarded_projection_hit_skips_full_coverage_inventory(canonical_project, monkeypatch):
    from local_ai_hub import repo_agent_state
    from local_ai_hub.projection_guards import projection_guards_current

    root, state, _ = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert projection_guards_current(con)

    def unexpected_scan(*args):
        pytest.fail("A guarded cache hit must not enumerate projection records")

    with monkeypatch.context() as patch:
        patch.setattr(repo_agent_state, "_projection_records_with_presence", unexpected_scan)
        assert ensure_agent_state_projection_current(root, state)["rebuilt"] is False
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con, con:
        con.execute("DELETE FROM agent_tasks_projection")
        assert con.execute("SELECT COUNT(*) FROM agent_project_projection_snapshots").fetchone()[0] == 0
    assert ensure_agent_state_projection_current(root, state)["success"]


def test_missing_projection_guard_falls_back_to_coverage_check(canonical_project):
    from local_ai_hub.projection_guards import projection_guards_current

    root, state, _ = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con, con:
        con.execute("DROP TRIGGER guard_projection_task_delete")
        con.execute("DELETE FROM agent_tasks_projection")
        assert not projection_guards_current(con)
    repaired = ensure_agent_state_projection_current(root, state)
    assert repaired["success"] and repaired["rebuilt"]["tasks"] == 1
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert projection_guards_current(con)


def test_corrupt_projection_snapshot_is_not_a_guarded_hit(canonical_project):
    root, state, _ = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con, con:
        snapshot = json.loads(con.execute(
            "SELECT generation FROM agent_project_projection_snapshots WHERE repo_root=?", (str(root),)
        ).fetchone()[0])
        snapshot[1] = "0" * 64
        con.execute("UPDATE agent_project_projection_snapshots SET generation=? WHERE repo_root=?",
                    (json.dumps(snapshot), str(root)))
    result = ensure_agent_state_projection_current(root, state)
    assert result["success"] and result["rebuilt"]


def test_legacy_projection_snapshot_upgrades_guards_on_rebuild(canonical_project):
    from local_ai_hub.projection_guards import guard_definitions, projection_guards_current

    root, state, _ = canonical_project
    assert rebuild_agent_state_projection(root, state)["success"]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con, con:
        snapshot = json.loads(con.execute(
            "SELECT generation FROM agent_project_projection_snapshots WHERE repo_root=?", (str(root),)
        ).fetchone()[0])
        snapshot[0][0] = 6
        con.execute("UPDATE agent_project_projection_snapshots SET generation=? WHERE repo_root=?",
                    (json.dumps(snapshot[:2]), str(root)))
        for kind, name, _, _ in guard_definitions():
            con.execute(f"DROP {kind.upper()} {name}")
        assert not projection_guards_current(con)
    result = ensure_agent_state_projection_current(root, state)
    assert result["success"] and result["rebuilt"]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert projection_guards_current(con)
        current = json.loads(con.execute(
            "SELECT generation FROM agent_project_projection_snapshots WHERE repo_root=?", (str(root),)
        ).fetchone()[0])
        assert current[0][0] == 7 and len(current) == 3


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


def test_concurrent_misses_rebuild_only_once(canonical_project, monkeypatch):
    from local_ai_hub import repo_agent_state

    root, state, _ = canonical_project
    # This test exercises rebuild coalescing; keep the generation watcher out
    # so all three callers reach the deliberately synchronized cold scan.
    monkeypatch.setattr(repo_agent_state, "_projection_watching_supported", lambda: False)
    gate = Barrier(3)
    original = repo_agent_state._projection_generation
    entered = set()
    lock = Lock()

    def synchronized_generation(path):
        result = original(path)
        name = current_thread().name
        with lock:
            first = name not in entered
            entered.add(name)
        if first:
            gate.wait(timeout=10)
        return result

    monkeypatch.setattr(repo_agent_state, "_projection_generation", synchronized_generation)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: ensure_agent_state_projection_current(root, state), range(3)))
    assert all(item["success"] for item in results)
    assert sum(item["rebuilt"] is not False for item in results) == 1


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
    cached = ensure_agent_state_projection_current(root, state)
    assert cached["success"] and cached["rebuilt"] is False
    assert cached["retained_runtime_tasks"] == 1
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con, con:
        con.execute("UPDATE agent_tasks_projection SET owner='runtime-agent-2'")
    changed = ensure_agent_state_projection_current(root, state)
    assert changed["success"] and changed["rebuilt"] is not False
    assert changed["retained_runtime_tasks"] == 1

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
