from __future__ import annotations

import sqlite3
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

import pytest

from local_ai_hub.change_snapshot_sessions import DATABASE_NAME
from local_ai_hub.change_snapshot_sessions import (
    advance_session,
    create_schema,
    create_session,
    count_graph_records,
    count_path_records,
    mark_stale,
    read_path_page,
    read_path_record,
    read_session,
    store_path_records,
    verify_schema,
    verify_runtime_schema,
)
from local_ai_hub.services import ServiceRepositoryMixin
from local_ai_hub.split_changes import run_split_changes


def _store(tmp_path):
    database = tmp_path / "change_snapshot_sessions.sqlite3"
    create_schema(database)
    return database


@pytest.mark.parametrize("inventory_count", [None, 9])
def test_finalized_page_counts_paths_once(monkeypatch, inventory_count):
    import json
    from unittest.mock import MagicMock
    from local_ai_hub import change_snapshot_sessions as sessions

    observation_id = "a" * 64
    result = {"observed_change_set_id": observation_id}
    if inventory_count is not None:
        result["inventory_file_count"] = inventory_count
    connection = MagicMock()
    connection.execute.return_value.fetchone.return_value = ("session", json.dumps({"result": result}))
    count = MagicMock(return_value=7)
    monkeypatch.setattr(sessions, "_connect", lambda _: connection)
    monkeypatch.setattr(sessions, "read_path_page", lambda *args, **kwargs: [])
    monkeypatch.setattr(sessions, "count_path_records", count)
    page = sessions.read_finalized_observation("unused", observation_id=observation_id, canonical_root="root")
    assert page["total_files"] == (7 if inventory_count is None else inventory_count)
    assert page["cluster_count"] == 7
    count.assert_called_once_with("unused", session_id="session")


def test_snapshot_rejects_edit_after_its_patch_was_revalidated(tmp_path, monkeypatch):
    import subprocess
    import local_ai_hub.change_snapshot_sessions as sessions
    from local_ai_hub.change_snapshot_sessions import read_finalization_state

    monkeypatch.setattr(sessions, "MAX_PAGE_PATHS", 1)


    root = tmp_path / "repo"
    root.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    database = state / DATABASE_NAME
    create_schema(database)

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.DEVNULL)

    git("init")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    for name in ("a.py", "b.py"):
        (root / name).write_text("value = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "base")
    for name in ("a.py", "b.py"):
        (root / name).write_text("value = 2\n", encoding="utf-8")

    service = _service(state, _GitEngine())
    root_name = str(root.resolve())
    result = service.split_changes(root_name)
    changed = False
    for _ in range(500):
        cursor = result.get("continuation_token")
        if not cursor or result.get("success") is False:
            break
        session = read_session(database, cursor=cursor, canonical_root=root_name)
        phase = read_finalization_state(database, session_id=session["session_id"])
        if phase and phase["phase"] == "post_graph_revalidation" and phase["cursor"] and not changed:
            (root / "a.py").write_text("value = 3\n", encoding="utf-8")
            changed = True
        result = service._continue_change_snapshot(root_name, cursor)
    assert changed
    assert result["success"] is False
    assert result["stale_reason"] == "post_revalidation_snapshot_changed"


def test_snapshot_session_reads_128_record_continuation_pages(tmp_path):
    database = _store(tmp_path)
    records = [
        {"path": f"scope_{index:03d}.py", "cluster": {"files": [f"scope_{index:03d}.py"]}}
        for index in range(128)
    ]
    session, _ = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="a" * 64,
        payload={"result": {"success": True}}, path_records=records,
    )

    page = read_path_page(database, session_id=session["session_id"], limit=128)

    assert len(page) == 128
    with pytest.raises(ValueError, match="limit must be 1 through 128"):
        read_path_page(database, session_id=session["session_id"], limit=129)


def test_session_cursor_survives_store_reopen_and_replays_committed_successor(tmp_path):
    database = _store(tmp_path)
    session, cursor = create_session(
        database,
        canonical_root="C:/repo",
        worktree_id="C:/repo/.git",
        snapshot_fingerprint="a" * 64,
        payload={"page": 0, "atoms": []},
    )

    resumed = read_session(database, cursor=cursor, canonical_root="C:/repo")
    assert resumed["session_id"] == session["session_id"]
    assert resumed["sequence"] == 0
    assert resumed["payload"] == {"page": 0, "atoms": []}

    advanced, next_cursor = advance_session(
        database,
        cursor=cursor,
        canonical_root="C:/repo",
        worktree_id="C:/repo/.git",
        snapshot_fingerprint="a" * 64,
        payload={"page": 1, "atoms": ["sha256"]},
        state="revalidating",
    )
    assert advanced["sequence"] == 1
    assert next_cursor and next_cursor != cursor
    replay = read_session(database, cursor=cursor, canonical_root="C:/repo")
    assert replay["replayed"] is True
    assert replay["recovery_cursor"] == next_cursor
    assert read_session(database, cursor=next_cursor, canonical_root="C:/repo")["payload"]["page"] == 1


def test_consumed_cursor_recovers_committed_successor_after_reopen(tmp_path):
    database = _store(tmp_path)
    _, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="f" * 64,
        payload={"page": 0},
    )
    advanced, next_cursor = advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="f" * 64, payload={"page": 1}, state="capturing",
    )
    assert next_cursor

    recovered = read_session(database, cursor=cursor, canonical_root="C:/repo")
    assert recovered["replayed"] is True
    assert recovered["recovery_cursor"] == next_cursor
    assert recovered["sequence"] == advanced["sequence"] == 1
    assert recovered["payload"] == {"page": 1}


def test_consumed_final_cursor_recovers_completed_observation(tmp_path):
    database = _store(tmp_path)
    _, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="f" * 64,
        payload={"result": {"success": True}},
    )
    payload = {"result": {"success": True, "observed_change_set_id": "a" * 64}}
    finalized, no_cursor = advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="f" * 64, payload=payload, state="finalized",
    )

    recovered = read_session(database, cursor=cursor, canonical_root="C:/repo")
    replayed, replay_cursor = advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="f" * 64, payload=payload, state="finalized",
    )

    assert no_cursor is None
    assert finalized["sequence"] == recovered["sequence"] == replayed["sequence"] == 1
    assert recovered["state"] == replayed["state"] == "finalized"
    assert recovered["recovery_cursor"] == ""
    assert replay_cursor is None
    assert recovered["payload"] == payload


def test_finalized_service_retry_recovers_complete_read_only_result(tmp_path):
    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    _, cursor = create_session(
        database, canonical_root=root, worktree_id="gitdir", snapshot_fingerprint="f" * 64,
        payload={"result": {"success": True, "commit_ready": False}},
    )
    advance_session(
        database, cursor=cursor, canonical_root=root, worktree_id="gitdir",
        snapshot_fingerprint="f" * 64,
        payload={"result": {
            "success": True, "commit_ready": False, "observed_change_set_id": "a" * 64,
        }},
        state="finalized",
    )

    recovered = _service(tmp_path, _PageEngine())._continue_change_snapshot(root, cursor)

    assert recovered["continuation_recovered"] is True
    assert recovered["continuation_state"] == "finalized"
    assert recovered["git_visible_observation_complete"] is True
    assert recovered["commit_ready"] is False
    assert "continuation_token" not in recovered


def test_session_creation_streams_path_records_into_bounded_pages(tmp_path):
    database = _store(tmp_path)
    consumed = []

    def records():
        for index in range(17):
            consumed.append(index)
            yield {"path": f"src/{index:03}.py", "capture_pending": True}

    session, _ = create_session(
        database,
        canonical_root="C:/repo",
        worktree_id="C:/repo/.git",
        snapshot_fingerprint="b" * 64,
        payload={"result": {"success": True}},
        path_records=records(),
    )

    assert consumed == list(range(17))
    assert count_path_records(database, session_id=session["session_id"]) == 17
    assert len(read_path_page(database, session_id=session["session_id"], limit=8)) == 8
    assert len(read_path_page(database, session_id=session["session_id"], offset=8, limit=8)) == 8
    assert len(read_path_page(database, session_id=session["session_id"], offset=16, limit=8)) == 1
    assert read_path_record(database, session_id=session["session_id"], path="src/007.py")["path"] == "src/007.py"


def test_graph_finalization_state_and_work_records_advance_atomically(tmp_path):
    from local_ai_hub.change_snapshot_sessions import (
        count_graph_records, query_graph_keys, read_finalization_state, read_graph_record, read_graph_records,
    )

    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="f" * 64,
        payload={"result": {"success": True}}, state="revalidating",
    )

    advanced, next_cursor = advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="f" * 64, payload={"result": {"success": True}, "page": 1},
        state="revalidating", finalization_state={"phase": "graph_index", "cursor": "a.py", "state": {"paths": 1}},
        graph_records=[("node", "group:a.py", {"path": "a.py"}), ("node_alt", "group:a.py", {})],
    )

    assert advanced["sequence"] == 1
    assert next_cursor
    assert read_finalization_state(database, session_id=session["session_id"]) == {
        "phase": "graph_index", "cursor": "a.py", "state": {"paths": 1},
    }
    assert read_graph_records(database, session_id=session["session_id"], record_type="node") == [
        {"path": "a.py", "key": "group:a.py"},
    ]
    assert read_graph_record(database, session_id=session["session_id"], record_type="node", record_key="group:a.py") == {
        "path": "a.py",
    }
    assert read_graph_record(database, session_id=session["session_id"], record_type="node", record_key="missing") is None
    assert count_graph_records(database, session_id=session["session_id"], record_type="node") == 1
    assert count_graph_records(database, session_id=session["session_id"], record_type="absent") == 0
    assert query_graph_keys(
        database, session_id=session["session_id"], record_types=["node", "node_alt"], limit=8,
    ) == {"keys": ["group:a.py"], "total": 1}
    with pytest.raises(ValueError, match="types"):
        query_graph_keys(database, session_id=session["session_id"], record_types=["node", []])
    replay = read_session(database, cursor=cursor, canonical_root="C:/repo")
    assert replay["replayed"] is True
    assert replay["recovery_cursor"] == next_cursor
    assert replay["sequence"] == advanced["sequence"]


def test_cursor_is_bound_to_root_worktree_and_snapshot(tmp_path):
    database = _store(tmp_path)
    _, cursor = create_session(
        database,
        canonical_root="C:/repo",
        worktree_id="C:/repo/.git/worktrees/a",
        snapshot_fingerprint="b" * 64,
        payload={"page": 0},
    )
    with pytest.raises(ValueError, match="does not match"):
        read_session(database, cursor=cursor, canonical_root="C:/elsewhere")
    with pytest.raises(ValueError, match="does not match"):
        read_session(database, cursor=cursor, canonical_root="C:/repo", worktree_id="C:/repo/.git")
    with pytest.raises(ValueError, match="does not match"):
        read_session(database, cursor=cursor, canonical_root="C:/repo", snapshot_fingerprint="c" * 64)


def test_session_store_refuses_missing_or_corrupt_schema(tmp_path):
    missing = tmp_path / "missing.sqlite3"
    assert not verify_schema(missing)
    with pytest.raises(RuntimeError, match="unavailable or corrupt"):
        read_session(missing, cursor="x" * 40, canonical_root="C:/repo")
    assert not missing.exists()

    database = _store(tmp_path)
    with closing(sqlite3.connect(database)) as con:
        con.execute("DROP TABLE change_snapshot_sessions")
    assert not verify_schema(database)


def test_runtime_schema_rejects_missing_accounting_trigger(tmp_path):
    from local_ai_hub.change_dependencies import advance_snapshot_dependency_graph

    database = _store(tmp_path)
    with closing(sqlite3.connect(database)) as con:
        con.execute("DROP TRIGGER change_snapshot_graph_update")
        con.commit()

    original = database.read_bytes()
    assert verify_runtime_schema(database) is False
    with pytest.raises(RuntimeError, match="unavailable or corrupt"):
        create_session(
            database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="f" * 64,
            payload={},
        )
    assert database.read_bytes() == original
    assert not database.with_name(f"{database.name}-wal").exists()
    assert not database.with_name(f"{database.name}-shm").exists()
    with pytest.raises(RuntimeError, match="unavailable or corrupt"):
        advance_snapshot_dependency_graph(database, "unused")
    with pytest.raises(RuntimeError, match="unavailable or corrupt"):
        advance_snapshot_dependency_graph(database, "unused", finalization_state={
            "phase": "graph_scc", "cursor": "", "state": {"scc_subphase": "reverse"},
        })


def test_runtime_snapshot_verification_during_wal_sidecar_creation(tmp_path, monkeypatch):
    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    _, cursor = _seed_capture(database, root)
    wal_path = database.with_name(f"{database.name}-wal")
    shm_path = database.with_name(f"{database.name}-shm")
    exists = Path.exists

    with closing(sqlite3.connect(database)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        assert exists(wal_path) and exists(shm_path)

        def exists_during_wal_open(path):
            # A separate filesystem stat can observe the WAL before SQLite creates it.
            return path != wal_path and exists(path)

        monkeypatch.setattr(Path, "exists", exists_during_wal_open)
        assert verify_runtime_schema(database)
        assert read_session(database, cursor=cursor, canonical_root=root)["sequence"] == 0


def test_runtime_rejects_pre_update_session_schema_without_migrating(tmp_path):
    from local_ai_hub.change_snapshot_sessions import (
        _create_schema_v2, migrate_v2_sessions_for_update, verify_schema_v3,
    )

    database = tmp_path / "sessions.sqlite3"
    _create_schema_v2(database)
    migrate_v2_sessions_for_update(database)

    assert verify_schema_v3(database)
    with pytest.raises(RuntimeError, match="unavailable or corrupt"):
        create_session(
            database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="a" * 64,
            payload={},
        )
    assert verify_schema_v3(database)
    assert not verify_schema(database)


def test_schema_v3_update_expires_active_cursor_and_preserves_finalized_observation(tmp_path):
    from local_ai_hub.change_snapshot_sessions import (
        _create_schema_v2, migrate_v2_sessions_for_update, migrate_v3_sessions_for_update, verify_schema_v3,
    )

    database = tmp_path / "sessions.sqlite3"
    _create_schema_v2(database)
    migrate_v2_sessions_for_update(database)
    with closing(sqlite3.connect(database)) as con:
        con.execute(
            """INSERT INTO change_snapshot_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("active", "C:/repo", "gitdir", "a" * 64, "", "capturing", 2, "b" * 64,
             "{}", 2, 1.0, 2.0, 100.0),
        )
        con.execute(
            """INSERT INTO change_snapshot_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("final", "C:/repo", "gitdir", "c" * 64, "d" * 64, "finalized", 3, "",
             '{"result":{"success":true}}', 26, 1.0, 2.0, 100.0),
        )
        con.commit()

    assert verify_schema_v3(database)
    migrate_v3_sessions_for_update(database)

    assert verify_schema(database)
    with closing(sqlite3.connect(database)) as con:
        assert con.execute(
            "SELECT session_id,state,cursor_digest,observation_id FROM change_snapshot_sessions ORDER BY session_id"
        ).fetchall() == [("active", "expired", "", ""), ("final", "finalized", "", "d" * 64)]
        assert con.execute("SELECT COUNT(*) FROM change_snapshot_cursor_replays").fetchone() == (0,)


def test_schema_v3_migration_serializes_concurrent_updaters(tmp_path, monkeypatch):
    from local_ai_hub.change_snapshot_sessions import (
        _create_schema_v2, migrate_v2_sessions_for_update, migrate_v3_sessions_for_update, verify_schema_v3,
    )

    database = tmp_path / "sessions.sqlite3"
    _create_schema_v2(database)
    migrate_v2_sessions_for_update(database)
    verified = verify_schema_v3
    gate = Barrier(2)

    def both_verified(path):
        assert verified(path)
        gate.wait(timeout=10)
        return True

    monkeypatch.setattr("local_ai_hub.change_snapshot_sessions.verify_schema_v3", both_verified)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(migrate_v3_sessions_for_update, database) for _ in range(2)]
        for future in futures:
            future.result(timeout=15)

    assert verify_schema(database)


def test_concurrent_cursor_replay_returns_same_committed_successor(tmp_path):
    database = _store(tmp_path)
    _, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="d" * 64,
        payload={"page": 0},
    )
    barrier = Barrier(2)

    def advance(page):
        barrier.wait()
        return advance_session(
            database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
            snapshot_fingerprint="d" * 64, payload={"page": page}, state="capturing",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(advance, (1, 2)))
    first, second = outcomes
    assert first[0]["session_id"] == second[0]["session_id"]
    assert first[0]["sequence"] == second[0]["sequence"] == 1
    assert first[1] == second[1]
    assert first[0]["payload"] == second[0]["payload"]
    assert {first[0]["replayed"], second[0]["replayed"]} == {False, True}


def _advance_session_in_process(database, cursor, page, barrier, outcomes):
    barrier.wait(timeout=15)
    try:
        advanced, recovery_cursor = advance_session(
            database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
            snapshot_fingerprint="e" * 64, payload={"page": page}, state="capturing",
        )
        outcomes.put((advanced["sequence"], recovery_cursor, advanced["payload"]["page"]))
    except ValueError as exc:
        outcomes.put(("error", str(exc)))
    else:
        outcomes.put((advanced["sequence"], recovery_cursor, advanced["payload"]["page"]))


def _advance_graph_session_and_terminate(
    database, session_id, cursor, finalization_state=None, snapshot_fingerprint="f" * 64,
):
    import os
    import local_ai_hub.change_dependencies as dependencies

    step = dependencies.advance_snapshot_dependency_graph(
        database, session_id, finalization_state=finalization_state, max_records=1,
    )
    advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint=snapshot_fingerprint,
        payload={
            "phase": step["finalization_state"]["phase"], "completed": 1,
            "checkpoint": step["finalization_state"],
        }, state="revalidating",
        finalization_state=step["finalization_state"], graph_records=step["graph_records"],
    )
    os._exit(0)


def _run_graph_phase_and_terminate(database, session_id, finalization_state):
    import os
    import local_ai_hub.change_dependencies as dependencies

    dependencies.advance_snapshot_dependency_graph(
        database, session_id, finalization_state=finalization_state, max_records=1,
    )
    os._exit(0)


def test_cross_process_cursor_replay_returns_same_committed_successor(tmp_path):
    import multiprocessing

    database = _store(tmp_path)
    _, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="e" * 64,
        payload={"page": 0},
    )
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    outcomes = context.Queue()
    workers = [
        context.Process(target=_advance_session_in_process, args=(database, cursor, page, barrier, outcomes))
        for page in (1, 2)
    ]

    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=20)
    for worker in workers:
        if worker.is_alive():
            worker.terminate()
            worker.join()

    assert [worker.exitcode for worker in workers] == [0, 0]
    first, second = outcomes.get(timeout=2), outcomes.get(timeout=2)
    assert first == second
    assert first[0] == 1
    assert first[2] in (1, 2)


def test_graph_phase_recovers_after_abrupt_process_termination(tmp_path):
    from local_ai_hub.change_snapshot_sessions import read_finalization_state, read_graph_record, read_path_record
    import multiprocessing
    import local_ai_hub.change_dependencies as dependencies

    graph_phases = ("graph_index", "graph_edges", "graph_scc", "graph_topology", "graph_annotations")
    for phase_index, target_phase in enumerate(graph_phases):
        database = tmp_path / f"{target_phase}.sqlite3"
        create_schema(database)
        session, cursor = create_session(
            database, canonical_root="C:/repo", worktree_id="gitdir",
            snapshot_fingerprint=str(phase_index) * 64,
            state="revalidating", payload={"phase": target_phase, "completed": 0},
        )
        clusters = [
            _dependency_cluster("pkg/consumer.py", 0, after=(".provider",)),
            _dependency_cluster("pkg/provider.py", 1),
        ]
        store_path_records(database, session_id=session["session_id"], records=[
            {"path": cluster["files"][0], "cluster": cluster} for cluster in clusters
        ])
        phase_state = None
        for _ in range(200):
            if phase_state is not None and phase_state["phase"] == target_phase:
                break
            step = dependencies.advance_snapshot_dependency_graph(
                database, session["session_id"], finalization_state=phase_state, max_records=128,
            )
            session, cursor = advance_session(
                database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
                snapshot_fingerprint=str(phase_index) * 64, payload=session["payload"],
                state="revalidating", finalization_state=step["finalization_state"],
                graph_records=step["graph_records"],
            )
            phase_state = step["finalization_state"]
        assert phase_state is not None and phase_state["phase"] == target_phase

        if target_phase == "graph_annotations":
            interrupted_worker = multiprocessing.get_context("spawn").Process(
                target=_run_graph_phase_and_terminate,
                args=(database, session["session_id"], phase_state),
            )
            interrupted_worker.start()
            interrupted_worker.join(timeout=20)
            if interrupted_worker.is_alive():
                interrupted_worker.terminate()
                interrupted_worker.join()
            assert interrupted_worker.exitcode == 0
            assert read_finalization_state(database, session_id=session["session_id"]) == phase_state
            annotated = read_path_record(database, session_id=session["session_id"], path="pkg/consumer.py")
            assert annotated is not None and "dependency_component_keys" in annotated["cluster"]

            replayed_step = dependencies.advance_snapshot_dependency_graph(
                database, session["session_id"], finalization_state=phase_state, max_records=1,
            )
            session, cursor = advance_session(
                database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
                snapshot_fingerprint=str(phase_index) * 64, payload=session["payload"],
                state="revalidating", finalization_state=replayed_step["finalization_state"],
                graph_records=replayed_step["graph_records"],
            )
            phase_state = replayed_step["finalization_state"]
            assert read_path_record(database, session_id=session["session_id"],
                                    path="pkg/consumer.py") == annotated

        worker = multiprocessing.get_context("spawn").Process(
            target=_advance_graph_session_and_terminate,
            args=(database, session["session_id"], cursor, phase_state, str(phase_index) * 64),
        )
        worker.start()
        worker.join(timeout=20)
        if worker.is_alive():
            worker.terminate()
            worker.join()
        assert worker.exitcode == 0, target_phase

        recovered, next_cursor = advance_session(
            database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
            snapshot_fingerprint=str(phase_index) * 64, payload={"phase": "wrong"}, state="capturing",
        )
        assert recovered["replayed"] is True, target_phase
        assert recovered["payload"]["completed"] == 1, target_phase
        assert next_cursor == recovered["recovery_cursor"], target_phase
        persisted = read_finalization_state(database, session_id=recovered["session_id"])
        assert recovered["payload"]["phase"] == persisted["phase"], target_phase
        assert persisted["phase"] in graph_phases, target_phase
        assert persisted == recovered["payload"]["checkpoint"], target_phase
        if target_phase == "graph_index":
            assert read_graph_record(database, session_id=recovered["session_id"],
                                     record_type="path_index", record_key="pkg/consumer.py") is not None
        if target_phase == "graph_annotations":
            assert read_graph_record(database, session_id=recovered["session_id"],
                                     record_type="graph_membership", record_key="group:pkg/consumer.py") is not None


def test_expired_session_rejects_cursor(tmp_path):
    database = _store(tmp_path)
    _, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="e" * 64,
        payload={"page": 0},
    )
    with closing(sqlite3.connect(database)) as con:
        con.execute("UPDATE change_snapshot_sessions SET expires_at=0")
        con.commit()
    with pytest.raises(ValueError, match="expired"):
        read_session(database, cursor=cursor, canonical_root="C:/repo")


def test_new_session_cleanup_removes_expired_records_and_keeps_live_sessions(tmp_path):
    database = _store(tmp_path)
    expired, _ = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="e" * 64,
        payload={"page": 0},
    )
    store_path_records(database, session_id=expired["session_id"], records=[
        {"path": "old.py", "status": " M", "atoms": [], "capture_pending": True},
    ])
    with closing(sqlite3.connect(database)) as con:
        con.execute("UPDATE change_snapshot_sessions SET expires_at=0 WHERE session_id=?", (expired["session_id"],))
        con.commit()

    live, _ = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="f" * 64,
        payload={"page": 0},
    )

    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT session_id FROM change_snapshot_sessions ORDER BY session_id").fetchall() == [
            (live["session_id"],),
        ]
        assert con.execute("SELECT COUNT(*) FROM change_snapshot_paths").fetchone() == (0,)


def test_new_snapshot_frees_per_root_slots_from_obsolete_active_sessions(tmp_path, monkeypatch):
    import local_ai_hub.change_snapshot_sessions as sessions

    database = _store(tmp_path)
    monkeypatch.setattr(sessions, "MAX_SESSIONS_PER_ROOT", 1)
    old, _ = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="1" * 64,
        payload={"page": 0},
    )

    current, _ = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="2" * 64,
        payload={"page": 0},
    )

    with closing(sqlite3.connect(database)) as con:
        states = dict(con.execute("SELECT session_id,state FROM change_snapshot_sessions"))
        active = con.execute(
            "SELECT COUNT(*) FROM change_snapshot_sessions WHERE canonical_root=? AND state IN ('capturing','revalidating')",
            ("C:/repo",),
        ).fetchone()[0]
    assert states[old["session_id"]] == "stale"
    assert states[current["session_id"]] == "capturing"
    assert active == 1


def test_new_session_preserves_per_root_limit_for_same_snapshot(tmp_path, monkeypatch):
    import local_ai_hub.change_snapshot_sessions as sessions

    database = _store(tmp_path)
    monkeypatch.setattr(sessions, "MAX_SESSIONS_PER_ROOT", 1)
    create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="1" * 64,
        payload={"page": 0},
    )

    with pytest.raises(ValueError, match="Git snapshot session limit reached"):
        create_session(
            database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="1" * 64,
            payload={"page": 0},
        )


def test_path_records_are_persisted_and_read_in_bounded_pages(tmp_path):
    database = _store(tmp_path)
    session, _ = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="f" * 64,
        payload={"inventory_count": 10},
    )
    records = [{"path": f"file-{index:02}.py", "status": " M", "atoms": [], "capture_pending": True} for index in range(10)]
    store_path_records(database, session_id=session["session_id"], records=records)
    assert count_path_records(database, session_id=session["session_id"]) == 10
    first = read_path_page(database, session_id=session["session_id"], limit=8)
    second = read_path_page(database, session_id=session["session_id"], after_path=first[-1]["path"], limit=8)
    assert [record["path"] for record in first] == [record["path"] for record in records[:8]]
    assert [record["path"] for record in second] == [record["path"] for record in records[8:]]
    assert len(read_path_page(database, session_id=session["session_id"], limit=9)) == 9
    assert len(read_path_page(database, session_id=session["session_id"], limit=9, pending="capture")) == 9
    with pytest.raises(ValueError, match="1 through 128"):
        read_path_page(database, session_id=session["session_id"], limit=129)
    with pytest.raises(ValueError, match="1 through 128"):
        read_path_page(database, session_id=session["session_id"], limit=129, pending="capture")
    from local_ai_hub.change_snapshot_sessions import read_finalized_observation
    with pytest.raises(ValueError, match="invalid finalized Git snapshot page"):
        read_finalized_observation(database, observation_id="a" * 64, canonical_root="C:/repo", limit=9)


def test_path_record_storage_budget_fails_atomically(tmp_path, monkeypatch):
    import local_ai_hub.change_snapshot_sessions as sessions

    database = _store(tmp_path)
    session, _ = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="f" * 64,
        payload={},
    )
    monkeypatch.setattr(sessions, "MAX_SESSION_PATH_BYTES", 8)
    with pytest.raises(ValueError, match="storage budget"):
        store_path_records(database, session_id=session["session_id"], records=[{"path": "large.txt", "body": "text"}])
    assert count_path_records(database, session_id=session["session_id"]) == 0


def test_path_pages_stop_at_byte_budget_without_skipping_next_record(tmp_path, monkeypatch):
    import local_ai_hub.change_snapshot_sessions as sessions

    database = _store(tmp_path)
    session, _ = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="f" * 64,
        payload={},
    )
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": "a", "body": "x" * 32}, {"path": "b", "body": "y" * 32},
    ])
    monkeypatch.setattr(sessions, "MAX_PAGE_BYTES", 64)
    first = read_path_page(database, session_id=session["session_id"], limit=8)
    second = read_path_page(database, session_id=session["session_id"], offset=len(first), limit=8)
    assert [record["path"] for record in first] == ["a"]
    assert [record["path"] for record in second] == ["b"]


def _group(path: str, atom_id: str, cluster_id: int) -> dict:
    return {
        "cluster_id": cluster_id,
        "group_key": f"group:{path}",
        "name": path.rsplit("/", 1)[-1],
        "category": "implementation",
        "files": [path],
        "changes": [{"path": path, "status": " M", "atoms": [{"atom_id": atom_id, "hunk_count": 0,
                       "hunks": [], "semantic": {"status": "unavailable"}}]}],
        "line_totals": {"unstaged": {"added": 1, "deleted": 1, "non_text_files": 0}},
        "risks": [],
    }


def _dependency_cluster(path: str, index: int, *, status: str = " M", before: tuple[str, ...] = (),
                        after: tuple[str, ...] = ()) -> dict:
    atom = {
        "atom_id": f"{index:064x}", "scope": "unstaged", "hunks": [],
        "semantic": {
            "status": "observed", "method": "python_ast_v3", "imports_before": list(before),
            "imports_after": list(after), "imports_before_truncated": False, "imports_truncated": False,
            "declarations_before": [], "declarations_after": [],
            "declarations_before_truncated": False, "declarations_truncated": False,
        },
    }
    return {
        "cluster_id": index, "group_key": f"group:{path}", "files": [path],
        "changes": [{"path": path, "status": status, "atoms": [atom]}], "risks": [],
    }


def test_dependency_graph_finalization_persists_bounded_progress(tmp_path):
    import local_ai_hub.change_dependencies as dependencies
    from local_ai_hub.change_snapshot_sessions import read_finalization_state, read_graph_records, read_path_record

    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="6" * 64,
        state="revalidating", payload={"result": {}},
    )
    other_session, _ = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="7" * 64,
        state="revalidating", payload={"result": {}},
    )
    clusters = [_dependency_cluster("a.py", 1), _dependency_cluster("b.py", 2)]
    clusters[0]["changes"][0]["atoms"][0]["semantic"].update(
        imports_after=["b"], declarations_after=["Item"]
    )
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in clusters
    ])

    first = dependencies.advance_snapshot_dependency_graph(database, session["session_id"], max_records=1)
    _, cursor = advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="6" * 64, payload=session["payload"], state="revalidating",
        finalization_state=first["finalization_state"], graph_records=first["graph_records"],
    )
    first_state = read_finalization_state(database, session_id=session["session_id"])
    first_graph_records = read_graph_records(database, session_id=session["session_id"], record_type="path_index")
    assert read_graph_records(database, session_id=other_session["session_id"], record_type="path_index") == []
    indexed_path = read_path_record(database, session_id=session["session_id"], path="a.py")
    assert indexed_path["cluster"]["changes"][0]["atoms"][0]["semantic"]["imports_after"] == ["b"]
    assert first_graph_records[0]["declarations"] == [{"name": "item", "stage": "after"}]
    import hashlib
    declaration_type = f"declaration_after_{hashlib.sha256(b'item').hexdigest()}"
    assert read_graph_records(database, session_id=session["session_id"], record_type=declaration_type) == [
        {"group_key": "group:a.py", "name": "item", "removed": False, "key": "a.py"},
    ]
    declaration_group_type = f"declaration_group_after_{hashlib.sha256(b'item').hexdigest()}"
    assert read_graph_records(database, session_id=session["session_id"], record_type=declaration_group_type) == [
        {"name": "item", "key": "group:a.py"},
    ]
    path_suffix_type = f"path_suffix_{hashlib.sha256(b'a.py').hexdigest()}"
    assert read_graph_records(database, session_id=session["session_id"], record_type=path_suffix_type) == [
        {"group_key": "group:a.py", "path": "a.py", "removed": False, "suffix": "a.py", "key": "a.py"},
    ]
    with pytest.raises(ValueError, match="scope"):
        dependencies.advance_snapshot_dependency_graph(
            database, session["session_id"], finalization_state=first_state,
            input_scope="selected_paths", max_records=1,
        )
    unscoped_state = {**first_state, "state": {**first_state["state"]}}
    unscoped_state["state"].pop("input_scope")
    with pytest.raises(ValueError, match="scope"):
        dependencies.advance_snapshot_dependency_graph(
            database, session["session_id"], finalization_state=unscoped_state, max_records=1,
        )
    second = dependencies.advance_snapshot_dependency_graph(
        database, session["session_id"], finalization_state=first_state, max_records=1,
    )
    advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="6" * 64, payload=session["payload"], state="revalidating",
        finalization_state=second["finalization_state"], graph_records=second["graph_records"],
    )
    second_state = read_finalization_state(database, session_id=session["session_id"])

    assert first["complete"] is False
    assert first_state["phase"] == "graph_index"
    assert first_state["cursor"] == "a.py"
    assert first_state["state"]["paths"] == 1
    assert len(first_graph_records) == 1
    assert second["complete"] is False
    assert second_state["phase"] == "graph_index"
    assert second_state["cursor"] == "b.py"
    assert second_state["state"]["paths"] == 2
    assert len(read_graph_records(database, session_id=session["session_id"], record_type="path_index")) == 2


def test_dependency_graph_index_splits_high_fanout_pages_without_losing_cursor(tmp_path):
    import hashlib
    import json
    import local_ai_hub.change_dependencies as dependencies
    from local_ai_hub.change_snapshot_sessions import (
        MAX_GRAPH_BATCH_RECORDS, MAX_GRAPH_INDEX_PAGE_PATHS, MAX_PAGE_BYTES,
        read_finalization_state,
    )

    database = _store(tmp_path)
    paths = []
    for index in range(15):
        path = "/".join(
            [f"pkg{index:02d}", *(f"layer{part:02d}" for part in range(15)), f"module{index:02d}.py"]
        )
        cluster = _dependency_cluster(path, index)
        paths.append({"path": path, "cluster": cluster})

    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="b" * 64,
        state="revalidating", payload={"result": {"success": True}},
    )
    store_path_records(database, session_id=session["session_id"], records=paths)
    phase = {
        "phase": "graph_index", "cursor": "",
        "state": {"paths": 0, "input_scope": "git_visible_changes"},
    }
    seen_keys = set()
    graph_index_progress = []
    while phase["phase"] == "graph_index":
        step = dependencies.advance_snapshot_dependency_graph(
            database, session["session_id"], finalization_state=phase,
            max_records=MAX_GRAPH_INDEX_PAGE_PATHS,
        )
        graph_records = step["graph_records"]
        _, cursor = advance_session(
            database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
            snapshot_fingerprint="b" * 64, payload=session["payload"], state="revalidating",
            finalization_state=step["finalization_state"], graph_records=graph_records,
        )
        assert len(graph_records) <= MAX_GRAPH_BATCH_RECORDS
        batch_bytes = sum(
            len(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8"))
            for _, _, value in graph_records
        )
        assert batch_bytes <= MAX_PAGE_BYTES
        batch_keys = [(kind, key) for kind, key, _ in graph_records]
        assert len(batch_keys) == len(set(batch_keys))
        assert not seen_keys.intersection(batch_keys)
        seen_keys.update(batch_keys)
        phase = read_finalization_state(database, session_id=session["session_id"])
        assert phase == step["finalization_state"]
        if phase["phase"] == "graph_index":
            graph_index_progress.append((phase["cursor"], phase["state"]["paths"]))
            assert phase["cursor"] == paths[phase["state"]["paths"] - 1]["path"]

    expected_keys = set()
    for record in paths:
        path = record["path"]
        group_key = record["cluster"]["group_key"]
        expected_keys.add(("path_index", path))
        expected_keys.add(("dependency_node", group_key))
        suffixes = {path, *(path[offset + 1:] for offset, char in enumerate(path) if char == "/")}
        for suffix in suffixes:
            digest = hashlib.sha256(suffix.encode("utf-8")).hexdigest()
            expected_keys.add((f"path_suffix_{digest}", path))
            expected_keys.add((f"path_suffix_group_{digest}", group_key))
    with closing(sqlite3.connect(database)) as connection:
        stored_keys = connection.execute(
            "SELECT record_type,record_key FROM change_snapshot_graph_records WHERE session_id=?",
            (session["session_id"],),
        ).fetchall()

    assert phase["phase"] == "graph_edges"
    assert phase["state"]["paths"] == len(paths)
    assert len(graph_index_progress) == 2
    assert graph_index_progress[-1][1] == len(paths)
    assert len(stored_keys) == 540
    assert len(stored_keys) == len(set(stored_keys))
    assert set(stored_keys) == expected_keys == seen_keys


def test_snapshot_dependency_import_lookup_reports_ambiguous_indexed_declarations(tmp_path):
    import local_ai_hub.change_dependencies as dependencies

    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="8" * 64,
        state="revalidating", payload={"result": {}},
    )
    clusters = [
        _dependency_cluster("pkg/provider.php", 1),
        _dependency_cluster("vendor/provider.php", 2),
        _dependency_cluster("src/consumer.php", 3, after=("Provider",)),
    ]
    for cluster in clusters[:2]:
        cluster["changes"][0]["atoms"][0]["semantic"]["declarations_after"] = ["Provider"]
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in clusters
    ])
    indexed = dependencies.advance_snapshot_dependency_graph(database, session["session_id"], max_records=3)
    advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="8" * 64, payload=session["payload"], state="revalidating",
        finalization_state=indexed["finalization_state"], graph_records=indexed["graph_records"],
    )

    result = dependencies.resolve_snapshot_dependency_import(
        database, session_id=session["session_id"], source_path="src/consumer.php",
        import_name="Provider", suffix=".php",
    )

    assert result == {
        "count": 2,
        "paths": ["pkg/provider.php", "vendor/provider.php"],
        "group_count": 2,
        "groups": ["group:pkg/provider.php", "group:vendor/provider.php"],
        "stage": "after",
        "removed_declaration": False,
    }


def test_snapshot_dependency_import_lookup_resolves_relative_python_path(tmp_path):
    import local_ai_hub.change_dependencies as dependencies

    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="9" * 64,
        state="revalidating", payload={"result": {}},
    )
    clusters = [
        _dependency_cluster("src/pkg/provider.py", 1),
        _dependency_cluster("src/pkg/consumer.py", 2, after=(".provider",)),
    ]
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in clusters
    ])
    indexed = dependencies.advance_snapshot_dependency_graph(database, session["session_id"], max_records=2)
    advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="9" * 64, payload=session["payload"], state="revalidating",
        finalization_state=indexed["finalization_state"], graph_records=indexed["graph_records"],
    )

    result = dependencies.resolve_snapshot_dependency_import(
        database, session_id=session["session_id"], source_path="src/pkg/consumer.py",
        import_name=".provider", suffix=".py",
    )

    assert result == {
        "count": 1,
        "paths": ["src/pkg/provider.py"],
        "group_count": 1,
        "groups": ["group:src/pkg/provider.py"],
        "stage": "after",
        "removed_declaration": False,
    }


def test_snapshot_dependency_edges_persist_after_complete_index(tmp_path):
    import hashlib
    import json
    import local_ai_hub.change_dependencies as dependencies
    from local_ai_hub.change_snapshot_sessions import read_graph_records

    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="a" * 64,
        state="revalidating", payload={"result": {"success": True}},
    )
    clusters = [
        _dependency_cluster("src/pkg/consumer.py", 1, after=(".provider",)),
        _dependency_cluster("src/pkg/provider.py", 2),
    ]
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in clusters
    ])

    def persist(step):
        nonlocal session, cursor
        session, cursor = advance_session(
            database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
            snapshot_fingerprint="a" * 64, payload=session["payload"], state="revalidating",
            finalization_state=step["finalization_state"], graph_records=step["graph_records"],
        )

    step = dependencies.advance_snapshot_dependency_graph(database, session["session_id"], max_records=1)
    persist(step)
    step = dependencies.advance_snapshot_dependency_graph(
        database, session["session_id"], finalization_state=step["finalization_state"], max_records=1,
    )
    persist(step)
    step = dependencies.advance_snapshot_dependency_graph(
        database, session["session_id"], finalization_state=step["finalization_state"], max_records=1,
    )
    assert step["phase"] == "graph_edges"
    persist(step)
    edge_step = dependencies.advance_snapshot_dependency_graph(
        database, session["session_id"], finalization_state=step["finalization_state"], max_records=1,
    )
    persist(edge_step)
    edge_step = dependencies.advance_snapshot_dependency_graph(
        database, session["session_id"], finalization_state=edge_step["finalization_state"], max_records=1,
    )
    persist(edge_step)
    incomplete_edges = {
        **edge_step["finalization_state"],
        "state": {**edge_step["finalization_state"]["state"], "edge_paths": 1},
    }
    with pytest.raises(RuntimeError, match="incomplete"):
        dependencies.advance_snapshot_dependency_graph(
            database, session["session_id"], finalization_state=incomplete_edges, max_records=1,
        )
    complete_edges = dependencies.advance_snapshot_dependency_graph(
        database, session["session_id"], finalization_state=edge_step["finalization_state"], max_records=1,
    )

    edges = read_graph_records(database, session_id=session["session_id"], record_type="dependency_edge")
    nodes = read_graph_records(database, session_id=session["session_id"], record_type="dependency_node")
    out_type = f"dependency_edge_out_{hashlib.sha256(b'group:src/pkg/consumer.py').hexdigest()}"
    out_edges = read_graph_records(database, session_id=session["session_id"], record_type=out_type)
    assert edges == [{
        "source_group_key": "group:src/pkg/consumer.py",
        "target_group_key": "group:src/pkg/provider.py",
        "key": json.dumps(["group:src/pkg/consumer.py", "group:src/pkg/provider.py"], separators=(",", ":")),
    }]
    assert nodes == [{"key": "group:src/pkg/consumer.py"}, {"key": "group:src/pkg/provider.py"}]
    assert out_edges == [{
        "source_group_key": "group:src/pkg/consumer.py",
        "target_group_key": "group:src/pkg/provider.py",
        "key": "group:src/pkg/provider.py",
    }]
    assert complete_edges["phase"] == "graph_scc"
    assert complete_edges["finalization_state"]["state"]["edge_paths"] == 2


def test_snapshot_dependency_edge_step_preserves_hard_python_removal_order(tmp_path):
    import json
    import local_ai_hub.change_dependencies as dependencies
    from local_ai_hub.change_snapshot_sessions import read_graph_records

    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="b" * 64,
        state="revalidating", payload={"result": {"success": True}},
    )
    provider = _dependency_cluster("src/pkg/provider.py", 1, status="D")
    consumer = _dependency_cluster("src/pkg/consumer.py", 2, before=(".provider",))
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in (provider, consumer)
    ])

    def persist(step):
        nonlocal session, cursor
        session, cursor = advance_session(
            database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
            snapshot_fingerprint="b" * 64, payload=session["payload"], state="revalidating",
            finalization_state=step["finalization_state"], graph_records=step["graph_records"],
        )

    step = dependencies.advance_snapshot_dependency_graph(database, session["session_id"], max_records=2)
    persist(step)
    step = dependencies.advance_snapshot_dependency_graph(
        database, session["session_id"], finalization_state=step["finalization_state"], max_records=2,
    )
    persist(step)
    step = dependencies.advance_snapshot_dependency_graph(
        database, session["session_id"], finalization_state=step["finalization_state"], max_records=2,
    )
    persist(step)
    edge_step = dependencies.advance_snapshot_dependency_graph(
        database, session["session_id"], finalization_state=step["finalization_state"], max_records=2,
    )
    persist(edge_step)

    edge_key = json.dumps(
        ["group:src/pkg/provider.py", "group:src/pkg/consumer.py"], separators=(",", ":"),
    )
    edges = read_graph_records(database, session_id=session["session_id"], record_type="dependency_edge")
    hard = read_graph_records(database, session_id=session["session_id"], record_type="dependency_relation_hard")
    assert edges == [{
        "source_group_key": "group:src/pkg/provider.py",
        "target_group_key": "group:src/pkg/consumer.py",
        "key": edge_key,
    }]
    assert len(hard) == 1
    assert hard[0]["kind"] == "python_ast_import_removal"
    assert edge_step["finalization_state"]["state"]["stats"]["removal_edges"] == 1


def test_snapshot_dependency_scc_restarts_and_persists_cycle_membership(tmp_path):
    import hashlib
    import json
    import local_ai_hub.change_dependencies as dependencies
    from local_ai_hub.change_snapshot_sessions import read_finalization_state, read_graph_record, read_graph_records

    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="c" * 64,
        state="revalidating", payload={"result": {"success": True}},
    )
    graph_records = [("dependency_node", node, {}) for node in ("a", "b", "c")]
    for source, target in (("a", "b"), ("b", "a"), ("c", "a")):
        edge_key = json.dumps([source, target], separators=(",", ":"))
        edge = {"source_group_key": source, "target_group_key": target}
        graph_records.extend([
            ("dependency_edge", edge_key, edge),
            (f"dependency_edge_out_{hashlib.sha256(source.encode()).hexdigest()}", target, edge),
            (f"dependency_edge_in_{hashlib.sha256(target.encode()).hexdigest()}", source, edge),
                ("dependency_hard_edge", edge_key, edge),
                (f"dependency_hard_edge_out_{hashlib.sha256(source.encode()).hexdigest()}", target, edge),
                (f"dependency_hard_edge_in_{hashlib.sha256(target.encode()).hexdigest()}", source, edge),
        ])
    session, cursor = advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="c" * 64, payload=session["payload"], state="revalidating",
        finalization_state={
            "phase": "graph_scc", "cursor": "",
            "state": {"input_scope": "git_visible_changes", "stats": {}, "edge_paths": 0},
        }, graph_records=graph_records,
    )

    final_phase = None
    for _ in range(300):
        phase_state = read_finalization_state(database, session_id=session["session_id"])
        step = dependencies.advance_snapshot_dependency_graph(
            database, session_id=session["session_id"], finalization_state=phase_state, max_records=64,
        )
        session, cursor = advance_session(
            database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
            snapshot_fingerprint="c" * 64, payload=session["payload"], state="revalidating",
            finalization_state=step["finalization_state"], graph_records=step["graph_records"],
        )
        if step["phase"] == "graph_annotations":
            final_phase = step
            break

    membership_a = read_graph_record(database, session_id=session["session_id"],
                                     record_type="graph_membership", record_key="a")
    membership_b = read_graph_record(database, session_id=session["session_id"],
                                     record_type="graph_membership", record_key="b")
    membership_c = read_graph_record(database, session_id=session["session_id"],
                                     record_type="graph_membership", record_key="c")
    assert final_phase is not None
    assert membership_a == membership_b
    assert membership_a != membership_c
    order = [record["group_key"] for record in read_graph_records(
        database, session_id=session["session_id"], record_type="candidate_order",
    )]
    units = read_graph_records(database, session_id=session["session_id"], record_type="candidate_unit")
    assert order == ["a", "b", "c"]
    assert [unit["member_count"] for unit in units] == [2, 1]
    component = read_graph_record(
        database, session_id=session["session_id"], record_type="graph_component",
        record_key=membership_a["component_key"],
    )
    assert component["member_count"] == 2


def test_snapshot_dependency_annotations_finalize_persisted_plan_and_group_details(tmp_path, monkeypatch):
    import local_ai_hub.change_dependencies as dependencies
    from local_ai_hub.change_snapshot_sessions import read_path_record

    database = _store(tmp_path)
    cluster = _dependency_cluster("a.py", 0)
    group = cluster["group_key"]
    component_id = 1
    graph_records = [
        ("path_index", "a.py", {"group_key": group, "removed": False, "risks": []}),
        ("graph_membership", group, {"component_id": component_id, "component_key": "component:00000000000000000001"}),
        ("graph_component", "component:00000000000000000001", {"component_id": component_id, "member_count": 1}),
        ("graph_component_member_00000000000000000001", group, {}),
        ("candidate_order", "00000000000000000000", {"group_key": group}),
    ]
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="d" * 64,
        state="revalidating", payload={"result": {"success": True}},
        path_records=[{"path": "a.py", "cluster": cluster}],
    )
    state = {"phase": "graph_annotations", "cursor": "", "state": {
        "input_scope": "git_visible_changes", "stats": {
            "ambiguous": 0, "unmatched": 0, "imports": 0, "unavailable": 0,
            "truncated": 0, "removed_declarations": 0, "removal_edges": 0, "unresolved_removed": 0,
        }, "cyclic_unit_count": 0,
    }}
    session, cursor = advance_session(
        database, cursor=cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="d" * 64, payload=session["payload"], state="revalidating",
        finalization_state=state, graph_records=graph_records,
    )

    connections = 0
    original_connect = sqlite3.connect

    def count_connections(*args, **kwargs):
        nonlocal connections
        connections += 1
        return original_connect(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", count_connections)
        step = dependencies.advance_snapshot_dependency_graph(
            database, session_id=session["session_id"], finalization_state=state, max_records=1,
        )
    assert connections <= 2  # One bounded read page and one persisted write page.
    result = dependencies.advance_snapshot_dependency_graph(
        database, session_id=session["session_id"], finalization_state=step["finalization_state"], max_records=1,
    )

    stored = read_path_record(database, session_id=session["session_id"], path="a.py")
    assert result["complete"] is True
    assert result["dependency_plan"]["candidate_order_count"] == 1
    assert result["dependency_plan"]["candidate_commit_units_count"] == 1
    assert result["dependency_plan"]["coverage"]["input_scope"] == "git_visible_changes"
    assert result["dependency_plan"]["uncertain_candidates"] == []
    assert result["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == []
    assert "workspace_package_dependency" in result["dependency_plan"]["coverage"]["unmodeled_edge_classes"]
    assert stored["cluster"]["dependency_component_keys"] == [group]
    assert stored["cluster"]["dependency_group_candidates"] == []

    with pytest.raises(ValueError, match="graph state is invalid"):
        dependencies.advance_snapshot_dependency_graph(
            database, session["session_id"], finalization_state={"phase": "graph_annotations", "cursor": ""},
        )
    with closing(sqlite3.connect(database)) as con:
        con.execute("DROP TRIGGER change_snapshot_graph_update")
        con.commit()
    with pytest.raises(RuntimeError, match="unavailable or corrupt"):
        dependencies.advance_snapshot_dependency_graph(
            database, session["session_id"], finalization_state=state,
        )


class _PageEngine:
    def __init__(self, *, changed_atom: bool = False):
        self.changed_atom = changed_atom
        self.calls = 0

    def split_changes(self, _root: str, paths: list[str], **_kwargs):
        self.calls += 1
        clusters = [_group(
            path,
            (("f" if self.changed_atom and self.calls > 1 else "1") if path == "a.py" else "b") * 64,
            i + 1,
        ) for i, path in enumerate(paths)]
        return {
            "success": True,
            "root": "C:/repo",
            "total_files": len(paths),
            "inventory_file_count": 2,
            "snapshot_fingerprint": "a" * 64,
            "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
            "clusters": clusters,
            "unavailable_patch_scopes": [],
        }


def _seed_capture(database, root: str):
    result = {
        "success": True,
        "root": root,
        "total_files": 2,
        "inventory_file_count": 2,
        "snapshot_fingerprint": "a" * 64,
        "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
        "clusters": [_group("a.py", "1" * 64, 1), {
            "cluster_id": 2, "group_key": "group:b.py", "name": "b.py", "category": "implementation",
            "files": ["b.py"], "changes": [{"path": "b.py", "status": " M", "atoms": []}],
            "line_totals": {"unstaged": {"added": 1, "deleted": 1, "non_text_files": 0}}, "risks": [],
        }],
        "unavailable_patch_scopes": [{"path": "b.py", "scope": "unstaged", "reason": "analysis_budget"}],
    }
    records = [
        {"path": "a.py", "cluster": result["clusters"][0], "unavailable_patch_scopes": [],
         "capture_pending": False, "revalidation_pending": True},
        {"path": "b.py", "cluster": result["clusters"][1],
         "unavailable_patch_scopes": result["unavailable_patch_scopes"],
         "capture_pending": True, "revalidation_pending": False},
    ]
    return create_session(
        database, canonical_root=root, worktree_id="C:/repo/.git", snapshot_fingerprint="a" * 64,
        payload={"result": {key: value for key, value in result.items()
                             if key not in {"clusters", "unavailable_patch_scopes"}}},
        path_records=records,
    )


def _service(tmp_path, engine):
    service = object.__new__(ServiceRepositoryMixin)
    service.config = {"server": {"state_dir": str(tmp_path)}}
    service.deterministic = engine
    service.artifacts = type("ArtifactStore", (), {"put_json": staticmethod(lambda *_args, **_kwargs: "art_page")})()
    return service


def test_snapshot_capture_preserves_file_relation_metadata(tmp_path):
    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    relation = {
        "relation_id": "e" * 64, "kind": "rename", "source_path": "old.py",
        "destination_path": "new.py", "similarity_percent": 100,
        "method": "git_similarity", "certainty": "heuristic_candidate",
        "ordering_applied": False, "scope": "staged",
    }
    cluster = _group("new.py", "b" * 64, 2)
    cluster["changes"][0]["file_relations"] = [relation]
    result = {
        "success": True, "root": root, "total_files": 1, "inventory_file_count": 1,
        "snapshot_fingerprint": "a" * 64, "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
        "file_relation_coverage": {"status": "candidate_only", "scopes": ["staged"]},
    }
    _, cursor = create_session(
        database, canonical_root=root, worktree_id="C:/repo/.git", snapshot_fingerprint="a" * 64,
        payload={"result": result}, path_records=[{
            "path": "new.py", "cluster": cluster, "capture_pending": True,
            "revalidation_pending": False,
        }],
    )

    response = _service(tmp_path, _PageEngine())._continue_change_snapshot(root, cursor)

    change = response["clusters"][0]["changes"][0]
    assert change["file_relations"] == [relation]
    assert response["file_relation_coverage"] == result["file_relation_coverage"]


def _finish_dependency_graph(database, session, cursor, *, canonical_root, worktree_id, snapshot_fingerprint, max_records=64):
    import local_ai_hub.change_dependencies as dependencies
    from local_ai_hub.change_snapshot_sessions import read_finalization_state

    for _ in range(20_000):
        state = read_finalization_state(database, session_id=session["session_id"])
        step = dependencies.advance_snapshot_dependency_graph(
            database, session_id=session["session_id"], finalization_state=state, max_records=max_records,
        )
        if step["complete"]:
            return step["dependency_plan"], session, cursor
        session, cursor = advance_session(
            database, cursor=cursor, canonical_root=canonical_root,
            worktree_id=worktree_id, snapshot_fingerprint=snapshot_fingerprint,
            payload=session["payload"], state="revalidating",
            finalization_state=step["finalization_state"], graph_records=step["graph_records"],
        )
    raise AssertionError("snapshot dependency graph exceeded continuation bound")


def _project_snapshot(database, session_id, result, dependency_plan):
    from local_ai_hub.service_repository import (
        _advance_snapshot_projection, _finalize_snapshot_result, _new_snapshot_projection,
    )

    projection = _new_snapshot_projection(result, dependency_plan)
    for _ in range(1000):
        if _advance_snapshot_projection(database, session_id, projection):
            return _finalize_snapshot_result(result, projection_state=projection)
    raise AssertionError("snapshot projection exceeded continuation bound")


def test_streamed_soft_import_cycle_does_not_form_joint_commit_unit(tmp_path):
    from local_ai_hub.change_commit_preflight import commit_preflight
    from local_ai_hub.change_snapshot_sessions import read_path_record

    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="b" * 64,
        state="revalidating", payload={"result": {"success": True}},
    )
    clusters = [
        _dependency_cluster("a.py", 1, after=("b",)),
        _dependency_cluster("b.py", 2, after=("a",)),
    ]
    for cluster in clusters:
        cluster["changes"][0]["atoms"][0]["semantic"]["method"] = "heuristic_imports_v1"
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in clusters
    ])

    dependency_plan, session, _ = _finish_dependency_graph(
        database, session, cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="b" * 64,
    )
    result = _project_snapshot(database, session["session_id"], {
        "success": True, "comparison": None, "git_visible_observation_complete": True,
        "observed_change_set_id": "1" * 64, "inventory_file_count": 2,
        "total_files": 2, "root": "C:/repo", "snapshot_fingerprint": "b" * 64,
    }, dependency_plan)

    assert dependency_plan["hard_dependencies"] == []
    assert len(dependency_plan["soft_dependencies"]) == 2
    assert dependency_plan["candidate_commit_units_count"] == 2
    groups = [read_path_record(database, session_id=session["session_id"], path=f"{name}.py")["cluster"]
              for name in ("a", "b")]
    assert all("dependency_cycle_requires_joint_commit" not in group["risks"] for group in groups)
    assert all(group["hard_dependency_group_candidates"] == [] for group in groups)
    result.update(success=True, comparison=None, observed_change_set_id="1" * 64,
                  git_visible_observation_complete=True, clusters=groups, dependency_plan=dependency_plan)
    preflight = commit_preflight(result, ["a.py"], "1" * 64)
    assert "unselected_dependency_candidates" not in preflight["blockers"]
    assert "partial_dependency_component" not in preflight["blockers"]


class _InitialPageEngine(_PageEngine):
    def __init__(self, initial: dict):
        super().__init__()
        self.initial = initial

    def split_changes(self, root: str, paths: list[str] | None, **_kwargs):
        if paths is None:
            return self.initial
        return super().split_changes(root, paths)


def test_continuation_captures_bounded_batch_without_expanding_response_page(tmp_path):
    from local_ai_hub.change_snapshot_sessions import count_pending_path_records

    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    paths = [f"module_{index:02d}.py" for index in range(20)]
    records = [
        {"path": path, "cluster": _group(path, f"{index + 1:064x}", index + 1),
         "capture_pending": True, "revalidation_pending": False}
        for index, path in enumerate(paths)
    ]
    _, cursor = create_session(
        database, canonical_root=root, worktree_id="C:/repo/.git", snapshot_fingerprint="a" * 64,
        payload={"result": {
            "success": True, "root": root, "total_files": len(paths),
            "inventory_file_count": len(paths), "snapshot_fingerprint": "a" * 64,
            "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
            "unavailable_patch_scopes": [],
        }},
        path_records=records,
    )
    service = _service(tmp_path, _PageEngine())

    response = service._continue_change_snapshot(root, cursor)

    session = read_session(database, cursor=response["continuation_token"], canonical_root=root)
    assert count_pending_path_records(
        database, session_id=session["session_id"], pending="capture",
    ) == 0
    assert response["continuation_state"] == "revalidating"
    assert len(response["clusters"]) <= 8


def test_continuation_retry_recovers_successor_without_reprocessing_page(tmp_path):
    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    _, cursor = _seed_capture(database, root)
    engine = _PageEngine()
    service = _service(tmp_path, engine)

    first = service._continue_change_snapshot(root, cursor)
    calls_after_commit = engine.calls
    recovered = service._continue_change_snapshot(root, cursor)

    assert recovered["continuation_recovered"] is True
    assert recovered["continuation_token"] == first["continuation_token"]
    assert recovered["continuation_sequence"] == first["continuation_sequence"]
    assert recovered["git_visible_observation_complete"] is False
    assert recovered["commit_ready"] is False
    assert engine.calls == calls_after_commit


def test_concurrent_service_continuations_return_one_committed_page(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    _, cursor = _seed_capture(database, root)
    barrier = Barrier(2)
    delegate = _PageEngine()

    class ConcurrentEngine:
        def split_changes(self, requested_root, paths, **kwargs):
            barrier.wait(timeout=10)
            return delegate.split_changes(requested_root, paths, **kwargs)

    service = _service(tmp_path, ConcurrentEngine())
    with ThreadPoolExecutor(max_workers=2) as executor:
        pending = [executor.submit(service._continue_change_snapshot, root, cursor) for _ in range(2)]
        outcomes = []
        for future in pending:
            error = future.exception()
            outcomes.append(error if error is not None else future.result())

    assert all(isinstance(result, dict) for result in outcomes), outcomes
    first, second = outcomes
    assert first.get("success") is True and second.get("success") is True, outcomes
    assert first["continuation_token"] == second["continuation_token"]
    assert first["continuation_sequence"] == second["continuation_sequence"] == 1
    assert {first.get("continuation_recovered", False), second.get("continuation_recovered", False)} == {False, True}


def test_split_changes_starts_server_session_for_remaining_scopes(tmp_path):
    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    initial = {
        "success": True,
        "root": root,
        "total_files": 2,
        "inventory_file_count": 2,
        "snapshot_fingerprint": "a" * 64,
        "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
        "clusters": [_group("a.py", "1" * 64, 1), {
            "cluster_id": 2, "group_key": "group:b.py", "name": "b.py", "category": "implementation",
            "files": ["b.py"], "changes": [{"path": "b.py", "status": " M", "atoms": []}],
            "line_totals": {"unstaged": {"added": 1, "deleted": 1, "non_text_files": 0}}, "risks": [],
        }],
        "unavailable_patch_scopes": [{"path": "b.py", "scope": "unstaged", "reason": "analysis_budget"}],
        "git_visible_observation_complete": False,
        "patch_coverage_complete": False,
        "commit_ready": False,
    }
    service = _service(tmp_path, _InitialPageEngine(initial))

    first = service.split_changes(root, mode="summary")
    assert first["success"] is True
    assert first["continuation_state"] == "capturing"
    assert first["continuation_token"]
    assert first["git_visible_observation_complete"] is False
    session = read_session(database, cursor=first["continuation_token"], canonical_root=root)
    assert "clusters" not in session["payload"]["result"]
    assert "pending_paths" not in session["payload"]
    assert count_path_records(database, session_id=session["session_id"]) == 2

    captured = service._continue_change_snapshot(root, first["continuation_token"])
    assert captured.get("continuation_token"), captured
    finalized = service._continue_change_snapshot(root, captured["continuation_token"])
    continuation_count = 0
    while finalized.get("continuation_token"):
        continuation_count += 1
        assert continuation_count <= 64, finalized
        finalized = service._continue_change_snapshot(root, finalized["continuation_token"])
    assert finalized["continuation_state"] == "finalized"
    assert finalized["git_visible_observation_complete"] is True


def test_split_changes_reports_snapshot_capacity_as_retryable(tmp_path, monkeypatch):
    import local_ai_hub.change_snapshot_sessions as sessions

    root = str(tmp_path.resolve())
    initial = {
        "success": True, "root": root, "total_files": 2, "inventory_file_count": 2,
        "snapshot_fingerprint": "a" * 64, "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
        "clusters": [_group("a.py", "1" * 64, 1), {
            "cluster_id": 2, "group_key": "group:b.py", "name": "b.py", "category": "implementation",
            "files": ["b.py"], "changes": [{"path": "b.py", "status": " M", "atoms": []}],
            "line_totals": {"unstaged": {"added": 1, "deleted": 1, "non_text_files": 0}}, "risks": [],
        }],
        "unavailable_patch_scopes": [{"path": "b.py", "scope": "unstaged", "reason": "analysis_budget"}],
        "git_visible_observation_complete": False, "patch_coverage_complete": False, "commit_ready": False,
    }

    def at_capacity(*_args, **_kwargs):
        raise ValueError("Git snapshot session limit reached for this repository")

    monkeypatch.setattr(sessions, "create_session", at_capacity)
    result = _service(tmp_path, _InitialPageEngine(initial)).split_changes(root, mode="summary")

    assert result["success"] is False
    assert result["status_code"] == 503
    assert result["terminal"] is False
    assert result["retryable"] is True


def test_snapshot_continuation_captures_and_revalidates_before_complete(tmp_path):
    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    _, cursor = _seed_capture(database, root)
    service = _service(tmp_path, _PageEngine())

    captured = service._continue_change_snapshot(root, cursor)
    assert captured["success"] is True
    assert captured["git_visible_observation_complete"] is False
    assert captured["continuation_state"] == "revalidating"
    assert captured["continuation_token"]

    finalized = service._continue_change_snapshot(root, captured["continuation_token"])
    while finalized.get("continuation_token"):
        finalized = service._continue_change_snapshot(root, finalized["continuation_token"])
    assert finalized["success"] is True
    assert finalized["continuation_state"] == "finalized"
    assert "continuation_token" not in finalized
    assert finalized["git_visible_observation_complete"] is True
    assert "candidate_order" not in finalized["dependency_plan"]
    assert finalized["dependency_plan"]["candidate_order_count"] == 2
    assert finalized["dependency_plan"]["group_details_available"] is True
    assert len(finalized["clusters"]) == 2
    assert all(cluster["changes"][0]["atoms"] for cluster in finalized["clusters"])

    detail_page = service.split_changes(
        root, mode="details", limit=1, offset=1,
        expected_revision=finalized["observed_change_set_id"],
    )
    assert detail_page["success"] is True
    assert detail_page["historical_session_observation"] is True
    assert detail_page["artifact_status"] == "stored"
    assert detail_page["artifact_id"] == "art_page"
    assert detail_page["offset"] == 1
    assert detail_page["has_more"] is False
    assert detail_page["next_offset"] is None
    assert detail_page["clusters"][0]["files"] == ["b.py"]
    assert "dependency_component_keys" in detail_page["clusters"][0]
    assert detail_page["commit_ready"] is False


def test_snapshot_capture_reduces_page_on_budget_exhaustion(tmp_path):
    from local_ai_hub.change_snapshot_sessions import read_finalized_observation

    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    paths = ["a.py", "b.py", "c.py"]
    fingerprint = "a" * 64
    session, cursor = create_session(
        database, canonical_root=root, worktree_id="C:/repo/.git", snapshot_fingerprint=fingerprint,
        state="capturing", payload={"capture_after_path": "", "result": {
            "success": True, "root": root, "total_files": 3, "inventory_file_count": 3,
            "snapshot_fingerprint": fingerprint, "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
            "unavailable_patch_scopes": [],
        }}, path_records=[
            {"path": path, "cluster": _dependency_cluster(path, index + 1),
             "capture_pending": True, "revalidation_pending": False}
            for index, path in enumerate(paths)
        ],
    )

    class BudgetEngine:
        def __init__(self):
            self.page_sizes = []

        def split_changes(self, _root, requested, **_kwargs):
            self.page_sizes.append(len(requested))
            transient = len(requested) > 1 and len(self.page_sizes) == 1
            return {
                "success": True, "snapshot_fingerprint": fingerprint,
                "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
                "clusters": [
                    _dependency_cluster(path, paths.index(path) + 1)
                    if not transient else {
                        **_dependency_cluster(path, paths.index(path) + 1),
                        "changes": [{"path": path, "status": " M", "atoms": []}],
                    }
                    for path in requested
                ],
                "unavailable_patch_scopes": [
                    {"path": path, "scope": "unstaged", "reason": "capture_budget_exhausted"}
                    for path in requested
                ] if transient else [],
            }

    engine = BudgetEngine()
    service = _service(tmp_path, engine)
    response = service._continue_change_snapshot(root, cursor)
    while response.get("continuation_token"):
        assert response["success"] is True, response
        response = service._continue_change_snapshot(root, response["continuation_token"])

    assert engine.page_sizes[:4] == [3, 1, 1, 1]
    assert response["git_visible_observation_complete"] is True
    clusters = []
    for offset in range(0, 3, 1):
        page = read_finalized_observation(
            database, observation_id=response["observed_change_set_id"], canonical_root=root,
            offset=offset, limit=1,
        )
        clusters.extend(page["clusters"])
    assert all(cluster["changes"][0]["atoms"] for cluster in clusters)


def test_snapshot_capture_grows_page_after_clean_budget_result(tmp_path):
    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    paths = [f"scope_{index:03d}.py" for index in range(100)]
    fingerprint = "a" * 64
    session, cursor = create_session(
        database, canonical_root=root, worktree_id="C:/repo/.git", snapshot_fingerprint=fingerprint,
        state="capturing", payload={"capture_after_path": "", "result": {
            "success": True, "root": root, "total_files": len(paths), "inventory_file_count": len(paths),
            "snapshot_fingerprint": fingerprint, "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
            "unavailable_patch_scopes": [],
        }}, path_records=[
            {"path": path, "cluster": _dependency_cluster(path, index + 1),
             "capture_pending": True, "revalidation_pending": False}
            for index, path in enumerate(paths)
        ],
    )

    class FastEngine:
        def __init__(self):
            self.page_sizes = []

        def split_changes(self, _root, requested, **_kwargs):
            self.page_sizes.append(len(requested))
            return {
                "success": True, "snapshot_fingerprint": fingerprint,
                "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
                "clusters": [_dependency_cluster(path, paths.index(path) + 1) for path in requested],
                "unavailable_patch_scopes": [],
            }

    engine = FastEngine()
    service = _service(tmp_path, engine)
    first = service._continue_change_snapshot(root, cursor)
    second = service._continue_change_snapshot(root, first["continuation_token"])

    assert first["success"] is True
    assert second["success"] is True
    assert engine.page_sizes == [32, 64]


def test_cancelled_snapshot_continuation_keeps_cursor_reusable(tmp_path):
    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    _, cursor = _seed_capture(database, root)
    service = _service(tmp_path, _PageEngine())
    cancel_event = Event()
    cancel_event.set()

    cancelled = service._continue_change_snapshot(root, cursor, cancel_event=cancel_event)
    unchanged = read_session(database, cursor=cursor, canonical_root=root)
    resumed = service._continue_change_snapshot(root, cursor)

    assert cancelled["cancelled"] is True
    assert unchanged["state"] == "capturing"
    assert unchanged["sequence"] == 0
    assert resumed["success"] is True


def test_import_dependency_finalization_never_materializes_the_full_snapshot_graph(tmp_path, monkeypatch):
    import local_ai_hub.change_dependencies as dependencies

    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="9" * 64,
        payload={"result": {}},
    )

    clusters = [_dependency_cluster("pkg/provider.py", 0, after=("src.consumer",))]
    clusters.extend(_dependency_cluster(f"other/file_{index:03}.py", index + 1) for index in range(129))
    clusters.append(_dependency_cluster("src/consumer.py", 130, after=("pkg.provider",)))
    records = [{"path": cluster["files"][0], "cluster": cluster} for cluster in clusters]
    store_path_records(database, session_id=session["session_id"], records=records)

    annotated_batches = []
    annotate = dependencies.annotate_dependencies

    def bounded_annotate(groups, **kwargs):
        annotated_batches.append(len(groups))
        return annotate(groups, **kwargs)

    monkeypatch.setattr(dependencies, "annotate_dependencies", bounded_annotate)
    dependency_plan, session, _ = _finish_dependency_graph(
        database, session, cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="9" * 64,
    )
    result = _project_snapshot(
        database, session["session_id"],
        {"inventory_file_count": len(clusters), "total_files": len(clusters),
         "root": "C:/repo", "snapshot_fingerprint": "9" * 64}, dependency_plan,
    )

    assert annotated_batches == []
    assert any(
        edge["source_group_key"] == "group:src/consumer.py"
        and edge["target_group_key"] == "group:pkg/provider.py"
        and edge["kind"] == "consumer_requires_provider"
        for edge in result["dependency_plan"]["hard_dependencies"]
    )
    assert not result["dependency_plan"]["soft_dependencies"]
    assert result["dependency_plan"]["cyclic_unit_count"] == 1
    assert result["dependency_plan"]["candidate_commit_units_count"] == 130
    cyclic_page = read_path_page(database, session_id=session["session_id"], offset=129, limit=8)
    assert all("dependency_cycle_requires_joint_commit" in record["cluster"]["risks"]
               for record in cyclic_page)


def test_snapshot_identity_is_independent_of_projection_page_boundaries(tmp_path, monkeypatch):
    import local_ai_hub.change_snapshot_sessions as sessions

    database = _store(tmp_path)
    session, _ = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="4" * 64,
        payload={"result": {}},
    )
    clusters = [_dependency_cluster(f"src/{index}.py", index) for index in range(5)]
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in clusters
    ])
    result = {"root": "C:/repo", "snapshot_fingerprint": "4" * 64,
              "inventory_file_count": 5, "total_files": 5}
    dependency_plan = {"group_details_available": True}

    monkeypatch.setattr(sessions, "MAX_REVALIDATION_PAGE_PATHS", 1)
    one_path_pages = _project_snapshot(database, session["session_id"], dict(result), dependency_plan)
    monkeypatch.setattr(sessions, "MAX_REVALIDATION_PAGE_PATHS", 3)
    three_path_pages = _project_snapshot(database, session["session_id"], dict(result), dependency_plan)

    assert one_path_pages["observed_change_set_id"] == three_path_pages["observed_change_set_id"]
    assert one_path_pages["observed_change_set_id"] != ""


def test_session_dependency_graph_preserves_hard_python_import_removal_order(tmp_path):
    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="8" * 64,
        payload={"result": {}},
    )
    clusters = [
        _dependency_cluster("pkg/provider.py", 0, status="D"),
        _dependency_cluster("src/consumer.py", 1, before=("pkg.provider",)),
    ]
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in clusters
    ])

    dependency_plan, session, _ = _finish_dependency_graph(
        database, session, cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="8" * 64,
    )
    result = _project_snapshot(
        database, session["session_id"],
        {"inventory_file_count": 2, "total_files": 2, "root": "C:/repo", "snapshot_fingerprint": "8" * 64},
        dependency_plan,
    )

    assert result["dependency_plan"]["removed_import_ordering_edges"] == 1
    assert result["dependency_plan"]["hard_dependencies"] == [{
        "source_group_key": "group:pkg/provider.py",
        "target_group_key": "group:src/consumer.py",
        "kind": "consumer_import_removed_before_provider_delete",
        "evidence": [{"source": "src/consumer.py", "target": "pkg/provider.py", "kind": "python_ast_import_removal"}],
        "evidence_omitted": 0,
    }]


def test_session_dependency_graph_reports_hard_unique_python_import(tmp_path):
    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="a" * 64,
        payload={"result": {}},
    )
    provider = _dependency_cluster("pkg/provider.py", 0)
    consumer = _dependency_cluster("src/consumer.py", 1, after=("pkg.provider",))
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in (provider, consumer)
    ])

    dependency_plan, session, _ = _finish_dependency_graph(
        database, session, cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="a" * 64,
    )
    result = _project_snapshot(
        database, session["session_id"],
        {"inventory_file_count": 2, "total_files": 2, "root": "C:/repo", "snapshot_fingerprint": "a" * 64},
        dependency_plan,
    )

    assert result["dependency_plan"]["hard_dependencies"] == [{
        "source_group_key": "group:src/consumer.py",
        "target_group_key": "group:pkg/provider.py",
        "kind": "consumer_requires_provider",
        "evidence": [{"source": "src/consumer.py", "target": "pkg/provider.py",
                      "kind": "python_ast_import_requires_provider"}],
        "evidence_omitted": 0,
    }]
    assert result["dependency_plan"]["soft_dependencies"] == []


def test_session_dependency_graph_ignores_imports_from_unavailable_semantics(tmp_path):
    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="a" * 64,
        payload={"result": {}},
    )
    provider = _dependency_cluster("pkg/provider.py", 0)
    consumer = _dependency_cluster("src/consumer.py", 1, after=("pkg.provider",))
    consumer["changes"][0]["atoms"][0]["semantic"]["status"] = "unavailable"
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in (provider, consumer)
    ])

    dependency_plan, _, _ = _finish_dependency_graph(
        database, session, cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="a" * 64,
    )

    assert dependency_plan["hard_dependencies"] == []
    assert dependency_plan["soft_dependencies"] == []
    assert dependency_plan["observed_import_count"] == 0
    assert dependency_plan["unavailable_semantic_scopes"] == 1


def test_session_dependency_graph_ignores_unavailable_php_declarations(tmp_path):
    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="a" * 64,
        payload={"result": {}},
    )
    provider = _dependency_cluster("src/Cache.php", 0)
    provider["changes"][0]["atoms"][0]["semantic"].update(
        status="unavailable", declarations_after=["Cache"],
    )
    consumer = _dependency_cluster("src/Payment.php", 1, after=("Cache",))
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in (provider, consumer)
    ])

    dependency_plan, _, _ = _finish_dependency_graph(
        database, session, cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="a" * 64,
    )

    assert dependency_plan["hard_dependencies"] == []
    assert dependency_plan["soft_dependencies"] == []
    assert dependency_plan["uncertain_candidates"][0]["kind"] == "incomplete_declaration_index_import_candidate"
    assert dependency_plan["incomplete_declaration_index_import_count"] == 1
    assert dependency_plan["unmatched_import_count"] == 0


def test_session_dependency_graph_does_not_resolve_truncated_php_declarations(tmp_path):
    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="a" * 64,
        payload={"result": {}},
    )
    provider = _dependency_cluster("src/cache.php", 0)
    provider["changes"][0]["atoms"][0]["semantic"].update(declarations_after=["Cache"])
    truncated = _dependency_cluster("src/other.php", 1)
    truncated["changes"][0]["atoms"][0]["semantic"].update(
        declarations_after=["Other"], declarations_truncated=True,
    )
    consumer = _dependency_cluster("src/payment.php", 2, after=("Cache",))
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in (provider, truncated, consumer)
    ])

    dependency_plan, _, _ = _finish_dependency_graph(
        database, session, cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="a" * 64,
    )

    assert dependency_plan["hard_dependencies"] == []
    assert dependency_plan["soft_dependencies"] == []
    assert dependency_plan["uncertain_candidates"][0]["kind"] == "incomplete_declaration_index_import_candidate"
    assert dependency_plan["incomplete_declaration_index_import_count"] == 1
    assert dependency_plan["unmatched_import_count"] == 0
    assert dependency_plan["ambiguous_import_count"] == 0


def test_session_dependency_graph_reports_hard_unique_js_ts_import(tmp_path):
    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="b" * 64,
        payload={"result": {}},
    )
    provider = _dependency_cluster("src/provider.ts", 0)
    consumer = _dependency_cluster("src/consumer.ts", 1, after=("./provider",))
    consumer["changes"][0]["atoms"][0]["semantic"].update(
        method="source_fact_delta_v6", imports_ast_complete=True,
    )
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in (provider, consumer)
    ])

    dependency_plan, session, _ = _finish_dependency_graph(
        database, session, cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="b" * 64,
    )
    result = _project_snapshot(
        database, session["session_id"],
        {"inventory_file_count": 2, "total_files": 2, "root": "C:/repo", "snapshot_fingerprint": "b" * 64},
        dependency_plan,
    )

    assert result["dependency_plan"]["hard_dependencies"] == [{
        "source_group_key": "group:src/consumer.ts",
        "target_group_key": "group:src/provider.ts",
        "kind": "consumer_requires_provider",
        "evidence": [{"source": "src/consumer.ts", "target": "src/provider.ts",
                      "kind": "js_ts_ast_import_requires_provider"}],
        "evidence_omitted": 0,
    }]
    assert result["dependency_plan"]["soft_dependencies"] == []


def test_session_workspace_package_dependency_is_hash_only_nonordering_candidate(tmp_path):
    import hashlib

    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="e" * 64,
        payload={"result": {}},
    )
    provider = _dependency_cluster("packages/shared/package.json", 0)
    second_provider = _dependency_cluster("packages/other/package.json", 1)
    consumer = _dependency_cluster("packages/app/package.json", 2)
    second_consumer = _dependency_cluster("packages/other-app/package.json", 3)
    digest = hashlib.sha256(b"@acme/shared").hexdigest()
    second_digest = hashlib.sha256(b"@acme/other").hexdigest()
    provider["changes"][0]["atoms"][0]["semantic"].update(
        method="source_fact_delta_v6", package_identity_hashes_after=[digest],
        package_identity_hashes_truncated=False,
    )
    consumer["changes"][0]["atoms"][0]["semantic"].update(
        method="source_fact_delta_v6", workspace_dependency_hashes_after=[digest],
        workspace_dependency_hashes_truncated=False, package_identity_hashes_truncated=False,
    )
    second_provider["changes"][0]["atoms"][0]["semantic"].update(
        method="source_fact_delta_v6", package_identity_hashes_after=[second_digest],
        package_identity_hashes_truncated=False,
    )
    second_consumer["changes"][0]["atoms"][0]["semantic"].update(
        method="source_fact_delta_v6", workspace_dependency_hashes_after=[second_digest],
        workspace_dependency_hashes_truncated=False, package_identity_hashes_truncated=False,
    )
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster}
        for cluster in (consumer, second_consumer, provider, second_provider)
    ])

    dependency_plan, session, _ = _finish_dependency_graph(
        database, session, cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="e" * 64, max_records=1,
    )
    result = _project_snapshot(
        database, session["session_id"],
        {"inventory_file_count": 4, "total_files": 4, "root": "C:/repo", "snapshot_fingerprint": "e" * 64},
        dependency_plan,
    )

    assert result["dependency_plan"]["uncertain_candidates"] == [{
        "source_group_key": "group:packages/app/package.json",
        "source": "packages/app/package.json",
        "kind": "workspace_package_dependency_candidate",
        "candidate_group_keys": ["group:packages/shared/package.json"],
        "candidate_groups_omitted": 0,
        "candidate_paths": ["packages/shared/package.json"],
        "candidate_paths_omitted": 0,
    }, {
        "source_group_key": "group:packages/other-app/package.json",
        "source": "packages/other-app/package.json",
        "kind": "workspace_package_dependency_candidate",
        "candidate_group_keys": ["group:packages/other/package.json"],
        "candidate_groups_omitted": 0,
        "candidate_paths": ["packages/other/package.json"],
        "candidate_paths_omitted": 0,
    }]
    assert result["dependency_plan"]["hard_dependencies"] == []
    assert result["dependency_plan"]["soft_dependencies"] == []
    assert result["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == ["workspace_package_dependency"]
    assert "@acme/" not in repr(result["dependency_plan"])


def test_session_dependency_graph_orders_js_ts_import_removal_before_provider_deletion(tmp_path):
    database = _store(tmp_path)
    session, cursor = create_session(
        database, canonical_root="C:/repo", worktree_id="gitdir", snapshot_fingerprint="c" * 64,
        payload={"result": {}},
    )
    provider = _dependency_cluster("src/provider.ts", 0, status=" D")
    consumer = _dependency_cluster("src/consumer.ts", 1, before=("./provider",))
    consumer["changes"][0]["atoms"][0]["semantic"].update(
        method="source_fact_delta_v6", imports_ast_complete=True,
    )
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster} for cluster in (provider, consumer)
    ])

    dependency_plan, session, _ = _finish_dependency_graph(
        database, session, cursor, canonical_root="C:/repo", worktree_id="gitdir",
        snapshot_fingerprint="c" * 64,
    )
    result = _project_snapshot(
        database, session["session_id"],
        {"inventory_file_count": 2, "total_files": 2, "root": "C:/repo", "snapshot_fingerprint": "c" * 64},
        dependency_plan,
    )

    assert result["dependency_plan"]["hard_dependencies"] == [{
        "source_group_key": "group:src/provider.ts",
        "target_group_key": "group:src/consumer.ts",
        "kind": "consumer_import_removed_before_provider_delete",
        "evidence": [{"source": "src/consumer.ts", "target": "src/provider.ts",
                      "kind": "js_ts_ast_import_removal"}],
        "evidence_omitted": 0,
    }]


def test_dependency_graph_storage_budget_fails_with_explicit_error(tmp_path, monkeypatch):
    import local_ai_hub.change_snapshot_sessions as sessions

    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    initial = {
        "success": True, "root": root, "inventory_file_count": 2, "total_files": 2,
        "snapshot_fingerprint": "7" * 64, "git_snapshot_metadata": {"git_dir": "gitdir"},
    }
    session, cursor = create_session(
        database, canonical_root=root, worktree_id="gitdir", snapshot_fingerprint="7" * 64,
        state="revalidating", payload={"result": initial},
    )
    clusters = [
        _dependency_cluster("pkg/provider.py", 0),
        _dependency_cluster("src/consumer.py", 1, after=("pkg.provider",)),
    ]
    store_path_records(database, session_id=session["session_id"], records=[
        {"path": cluster["files"][0], "cluster": cluster, "revalidation_pending": False} for cluster in clusters
    ])
    monkeypatch.setattr(sessions, "MAX_GRAPH_STATE_BYTES", 1)

    service = _service(tmp_path, _PageEngine())
    result = service._continue_change_snapshot(root, cursor)
    assert result["success"] is False
    assert "dependency graph storage budget exhausted" in result["error"]
    assert result["terminal"] is True
    assert result["commit_ready"] is False
    assert result["git_visible_observation_complete"] is False
    assert result["continuation_token"] == cursor
    assert read_session(database, cursor=cursor, canonical_root=root)["state"] == "revalidating"


def test_total_dependency_graph_storage_budget_fails_atomically(tmp_path, monkeypatch):
    import local_ai_hub.change_snapshot_sessions as sessions

    database = _store(tmp_path)
    monkeypatch.setattr(sessions, "MAX_TOTAL_GRAPH_STATE_BYTES", 10)
    first, first_cursor = create_session(
        database, canonical_root="C:/first", worktree_id="first", snapshot_fingerprint="1" * 64,
        payload={},
    )
    second, second_cursor = create_session(
        database, canonical_root="C:/second", worktree_id="second", snapshot_fingerprint="2" * 64,
        payload={},
    )
    advance_session(
        database, cursor=first_cursor, canonical_root="C:/first", worktree_id="first",
        snapshot_fingerprint="1" * 64, payload={}, state="capturing",
        graph_records=[("fact", "first", {"a": ""})],
    )

    with pytest.raises(ValueError, match="total dependency graph storage budget"):
        advance_session(
            database, cursor=second_cursor, canonical_root="C:/second", worktree_id="second",
            snapshot_fingerprint="2" * 64, payload={}, state="capturing",
            graph_records=[("fact", "second", {"a": ""})],
        )

    assert count_graph_records(database, session_id=first["session_id"], record_type="fact") == 1
    assert count_graph_records(database, session_id=second["session_id"], record_type="fact") == 0
    assert read_session(database, cursor=second_cursor, canonical_root="C:/second")["sequence"] == 0
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT graph_bytes FROM change_snapshot_graph_usage WHERE session_id=?",
                           (first["session_id"],)).fetchone() == (8,)
        assert con.execute("SELECT graph_bytes FROM change_snapshot_graph_total WHERE singleton=1").fetchone() == (8,)
    mark_stale(database, session_id=first["session_id"], canonical_root="C:/first")
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT graph_bytes FROM change_snapshot_graph_usage WHERE session_id=?",
                           (first["session_id"],)).fetchone() == (0,)
        assert con.execute("SELECT graph_bytes FROM change_snapshot_graph_total WHERE singleton=1").fetchone() == (0,)


def test_snapshot_changed_during_graph_finalization_is_marked_stale(tmp_path):
    root = str(tmp_path.resolve())
    database = _store(tmp_path)
    cluster = _group("a.py", "1" * 64, 1)
    result_data = {
        "success": True, "root": root, "total_files": 1, "inventory_file_count": 1,
        "snapshot_fingerprint": "a" * 64,
        "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
        "unavailable_patch_scopes": [],
    }
    session, cursor = create_session(
        database, canonical_root=root, worktree_id="C:/repo/.git", snapshot_fingerprint="a" * 64,
        state="revalidating", payload={"result": result_data},
        path_records=[{"path": "a.py", "cluster": cluster, "revalidation_pending": False}],
    )

    class _ChangedSnapshotEngine:
        def split_changes(self, _root, paths, **_kwargs):
            return {
                "success": True, "snapshot_fingerprint": "a" * 64,
                "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
                "clusters": [_group("a.py", "2" * 64, 1)] if paths else [],
                "unavailable_patch_scopes": [],
            }

    service = _service(tmp_path, _ChangedSnapshotEngine())
    response = service._continue_change_snapshot(root, cursor)
    for _ in range(100):
        if not response.get("continuation_token") or response["success"] is False:
            break
        response = service._continue_change_snapshot(root, response["continuation_token"])

    assert response["success"] is False
    assert response["stale_reason"] == "post_finalization_patch_changed"
    assert response["git_visible_observation_complete"] is False
    assert response["commit_ready"] is False
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT state FROM change_snapshot_sessions WHERE session_id=?",
                           (session["session_id"],)).fetchone() == ("stale",)
    with pytest.raises(ValueError, match="stale"):
        read_session(database, cursor=cursor, canonical_root=root)


def test_post_graph_revalidation_batches_internally_and_caps_public_page(tmp_path, monkeypatch):
    import local_ai_hub.change_snapshot_sessions as sessions
    import local_ai_hub.service_repository as repository
    from local_ai_hub.change_snapshot_sessions import read_finalization_state

    monkeypatch.setattr(sessions, "MAX_REVALIDATION_PAGE_PATHS", 64)
    monkeypatch.setattr(sessions, "MAX_PAGE_PATHS", 1)
    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    fingerprint = "b" * 64
    paths = [f"{letter}.py" for letter in "abc"]
    records = [
        {"path": path, "cluster": _group(path, f"{index + 1:064x}", index),
         "revalidation_pending": False}
        for index, path in enumerate(paths)
    ]
    session, cursor = create_session(
        database, canonical_root=root, worktree_id="gitdir", snapshot_fingerprint=fingerprint,
        state="revalidating", payload={"result": {
            "success": True, "root": root, "total_files": len(paths), "inventory_file_count": len(paths),
            "snapshot_fingerprint": fingerprint, "git_snapshot_metadata": {"git_dir": "gitdir"},
            "unavailable_patch_scopes": [],
        }}, path_records=records,
    )

    class Engine:
        def __init__(self):
            self.page_sizes = []

        def split_changes(self, _root, requested, **_kwargs):
            self.page_sizes.append(len(requested))
            return {
                "success": True, "snapshot_fingerprint": fingerprint,
                "git_snapshot_metadata": {"git_dir": "gitdir"},
                "clusters": [_group(path, f"{paths.index(path) + 1:064x}", paths.index(path)) for path in requested],
                "unavailable_patch_scopes": [],
            }

    engine = Engine()
    service = _service(tmp_path, engine)
    finalize_calls = []

    original_finalize = repository._finalize_snapshot_result

    def finalize(result, *, projection_state):
        finalize_calls.append(True)
        assert projection_state["dependency_plan"]["group_details_available"] is True
        return original_finalize(result, projection_state=projection_state)

    monkeypatch.setattr(repository, "_finalize_snapshot_result", finalize)
    response = service._continue_change_snapshot(root, cursor)
    assert response["continuation_state"] == "revalidating"
    assert response["continuation_token"]
    assert response["commit_ready"] is False
    assert len(response["clusters"]) <= 1
    for _ in range(100):
        if read_finalization_state(database, session_id=session["session_id"])["phase"] == "post_graph_revalidation":
            break
        assert response["success"] is True, response.get("error", response)
        assert response.get("continuation_token")
        response = service._continue_change_snapshot(root, response["continuation_token"])
        assert len(response["clusters"]) <= 1
    else:
        pytest.fail("snapshot graph finalization did not reach post-graph revalidation")
    assert finalize_calls == [True]
    assert [cluster["files"][0] for cluster in response["clusters"]] == ["a.py"]
    assert "finalization_phase" not in read_session(
        database, cursor=response["continuation_token"], canonical_root=root,
    )["payload"]
    assert read_finalization_state(database, session_id=session["session_id"])["cursor"] == "c.py"

    while response.get("continuation_token"):
        response = service._continue_change_snapshot(root, response["continuation_token"])
        assert response["success"] is True, response

    assert response["continuation_state"] == "finalized"
    assert engine.page_sizes
    assert max(engine.page_sizes) <= 64
    assert max(engine.page_sizes) > 1
    assert finalize_calls == [True]
    assert read_finalization_state(database, session_id=session["session_id"]) is None


def test_post_graph_revalidation_persists_smaller_budget_page(tmp_path):
    from local_ai_hub.change_snapshot_sessions import read_finalization_state

    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    fingerprint = "c" * 64
    paths = [f"{letter}.py" for letter in "abc"]
    result = {
        "success": True, "root": root, "total_files": len(paths), "inventory_file_count": len(paths),
        "snapshot_fingerprint": fingerprint, "git_snapshot_metadata": {"git_dir": "gitdir"},
        "unavailable_patch_scopes": [], "patch_coverage_complete": True, "commit_ready": False,
    }
    session, cursor = create_session(
        database, canonical_root=root, worktree_id="gitdir", snapshot_fingerprint=fingerprint,
        state="revalidating", payload={"result": result}, path_records=[
            {"path": path, "cluster": _dependency_cluster(path, index + 1), "revalidation_pending": False}
            for index, path in enumerate(paths)
        ],
    )
    finalization_result = {key: value for key, value in result.items() if key != "unavailable_patch_scopes"}
    _, cursor = advance_session(
        database, cursor=cursor, canonical_root=root, worktree_id="gitdir", snapshot_fingerprint=fingerprint,
        payload={"result": result}, state="revalidating", finalization_state={
            "phase": "post_graph_revalidation", "cursor": "", "state": {"result": finalization_result},
        },
    )

    class BudgetEngine:
        def __init__(self):
            self.page_sizes = []

        def split_changes(self, _root, requested, **_kwargs):
            self.page_sizes.append(len(requested))
            transient = len(requested) > 1 and len(self.page_sizes) == 1
            return {
                "success": True, "snapshot_fingerprint": fingerprint,
                "git_snapshot_metadata": {"git_dir": "gitdir"},
                "clusters": [
                    _dependency_cluster(path, paths.index(path) + 1)
                    if not transient else {
                        **_dependency_cluster(path, paths.index(path) + 1),
                        "changes": [{"path": path, "status": " M", "atoms": []}],
                    }
                    for path in requested
                ],
                "unavailable_patch_scopes": [
                    {"path": path, "scope": "unstaged", "reason": "recheck_budget"}
                    for path in requested
                ] if transient else [],
            }

    engine = BudgetEngine()
    service = _service(tmp_path, engine)
    retry = service._continue_change_snapshot(root, cursor)
    assert retry["success"] is False and retry.get("retryable") is True, retry
    assert retry["continuation_token"] and retry["continuation_token"] != cursor
    finalization = read_finalization_state(database, session_id=session["session_id"])
    assert finalization["state"]["page_limit"] == 1
    assert finalization["state"]["page_ceiling"] == 1

    response = service._continue_change_snapshot(root, retry["continuation_token"])
    while response.get("continuation_token"):
        assert response["success"] is True, response
        response = service._continue_change_snapshot(root, response["continuation_token"])
    assert response["success"] is True
    assert response["continuation_state"] == "finalized"
    assert engine.page_sizes == [3, 1, 1, 1, 0]


def test_snapshot_continuation_marks_changed_patch_stale(tmp_path):
    database = _store(tmp_path)
    root = str(tmp_path.resolve())
    _, cursor = _seed_capture(database, root)
    service = _service(tmp_path, _PageEngine(changed_atom=True))

    captured = service._continue_change_snapshot(root, cursor)
    stale = service._continue_change_snapshot(root, captured["continuation_token"])
    assert stale["success"] is False
    assert stale["restart_required"] is True
    assert stale["commit_ready"] is False
    assert stale["git_visible_observation_complete"] is False


class _GitEngine:
    git_status_timeout = 10
    _change_summary_cache = None
    _extract_source_facts = None

    @staticmethod
    def _root(root: str) -> str:
        return root

    def split_changes(self, root: str, paths: list[str] | None, **kwargs):
        from pathlib import Path
        import subprocess

        return run_split_changes(
            self, root, paths, path_type=Path, subprocess_module=subprocess,
            hidden_run_kwargs_fn=lambda: {}, **kwargs,
        )


def test_path_scoped_snapshot_reads_only_requested_git_paths(tmp_path):
    import subprocess
    from pathlib import Path
    from local_ai_hub.split_changes import run_hidden

    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=repo)

    git("init")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    for name in ("requested.py", "unrelated.py"):
        (repo / name).write_text("def value():\n    return 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "base")
    (repo / "requested.py").write_text("def value():\n    return 2\n", encoding="utf-8")
    (repo / "unrelated.py").write_text("def value():\n    return 3\n", encoding="utf-8")

    git_calls = []

    def observed_git(args, **kwargs):
        git_calls.append(tuple(args))
        return run_hidden(args, **kwargs)

    result = run_split_changes(
        _GitEngine(), str(Path(repo).resolve()), ["requested.py"],
        path_type=Path, subprocess_module=subprocess,
        hidden_run_kwargs_fn=lambda: {}, git_runner=observed_git,
        path_scoped_inventory=True,
    )

    assert result["success"] is True, result
    assert result["inventory_file_count"] == 1
    assert result["snapshot_fingerprint_scope"] == "selected_paths"
    status_calls = [call for call in git_calls if "status" in call]
    assert len(status_calls) == 2
    assert all(call[-2:] == ("--", "requested.py") for call in status_calls)
    assert all("unrelated.py" not in call for call in git_calls)
    streamed = run_split_changes(
        _GitEngine(), str(Path(repo).resolve()), ["requested.py"],
        path_type=Path, subprocess_module=subprocess,
        hidden_run_kwargs_fn=lambda: {}, path_scoped_inventory=True,
    )
    assert streamed["success"] is True, streamed
    assert streamed["inventory_file_count"] == 1


def test_missing_large_delta_session_never_falls_back_to_unpaged_observation(tmp_path, monkeypatch):
    import subprocess
    from pathlib import Path

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=tmp_path / "repo")

    repo = tmp_path / "repo"
    repo.mkdir()
    git("init")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    for index in range(9):
        (repo / f"component_{index}.txt").write_text("base\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "base")
    for index in range(9):
        (repo / f"component_{index}.txt").write_text("changed\n", encoding="utf-8")

    state_dir = tmp_path / "hub-state"
    create_schema(state_dir / DATABASE_NAME)
    engine = _GitEngine()
    calls = []
    original = engine.split_changes

    def count_calls(root, paths, **kwargs):
        calls.append(paths)
        return original(root, paths, **kwargs)

    monkeypatch.setattr(engine, "split_changes", count_calls)
    service = _service(state_dir, engine)
    result = service.split_changes(
        str(Path(repo).resolve()), mode="delta", expected_revision="b" * 64,
        current_observed_change_set_id="a" * 64,
    )

    assert result["success"] is False
    assert result["restart_required"] is True
    assert calls == [[]]


def test_session_summary_baseline_covers_all_paths_for_delta(tmp_path, monkeypatch):
    import subprocess
    from pathlib import Path

    from local_ai_hub.cache import SQLiteCache

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=tmp_path)

    git("init")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    names = [f"component_{index:02d}.txt" for index in range(10)]
    for name in names:
        (tmp_path / name).write_text("base\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "base")
    for index, name in enumerate(names):
        (tmp_path / name).write_text(f"changed {index}\n", encoding="utf-8")

    state_dir = tmp_path.parent / f"{tmp_path.name}-hub-state"
    create_schema(state_dir / DATABASE_NAME)
    service = _service(state_dir, _GitEngine())
    service.deterministic._change_summary_cache = SQLiteCache(
        state_dir / "change-summary.sqlite3", "snapshot-delta-test", ttl_seconds=3600, max_entries=32,
    )
    root = str(Path(tmp_path).resolve())
    result = service.split_changes(root, mode="summary")
    while result.get("continuation_token"):
        result = service.split_changes(root, mode="summary", continuation_token=result["continuation_token"])

    assert result["success"] is True, result
    assert result["git_visible_observation_complete"] is True
    assert result["baseline_stored"] is True
    for offset in range(0, result["cluster_count"], 8):
        page = service.split_changes(
            root, mode="summary", expected_revision=result["observed_change_set_id"],
            limit=8, offset=offset,
        )
        assert page["success"] is True, page
    revalidation_calls = []
    original_split_changes = service.deterministic.split_changes

    def count_revalidation(root, paths, **kwargs):
        revalidation_calls.append(paths)
        return original_split_changes(root, paths, **kwargs)

    monkeypatch.setattr(service.deterministic, "split_changes", count_revalidation)
    delta = service.split_changes(
        root, mode="delta", expected_revision=result["observed_change_set_id"],
        current_observed_change_set_id=result["observed_change_set_id"],
    )
    assert delta["success"] is True, delta
    assert delta["changed_group_count"] == 0
    assert revalidation_calls == [names]
    monkeypatch.setattr(service.deterministic, "split_changes", original_split_changes)
    for index, name in enumerate(names):
        (tmp_path / name).write_text(f"changed again {index}\n", encoding="utf-8")
    current = service.split_changes(root, mode="summary")
    while current.get("continuation_token"):
        current = service.split_changes(root, mode="summary", continuation_token=current["continuation_token"])
    assert current["success"] is True, current
    assert current["baseline_stored"] is True
    first_delta = service.split_changes(
        root, mode="delta", expected_revision=result["observed_change_set_id"],
        current_observed_change_set_id=current["observed_change_set_id"], limit=8,
    )
    assert first_delta["success"] is True, first_delta
    assert first_delta["has_more"] is True
    (tmp_path / names[-1]).write_text("changed after first delta page\n", encoding="utf-8")
    reobservations = []
    original_split_changes = service.deterministic.split_changes

    def count_reobservations(*args, **kwargs):
        reobservations.append(args[1] if len(args) > 1 else None)
        return original_split_changes(*args, **kwargs)

    monkeypatch.setattr(service.deterministic, "split_changes", count_reobservations)
    second_delta = service.split_changes(
        root, mode="delta", expected_revision=result["observed_change_set_id"],
        current_observed_change_set_id=current["observed_change_set_id"],
        continuation_revision=first_delta["continuation_revision"], limit=8,
        offset=first_delta["next_offset"],
    )
    assert second_delta["success"] is True, second_delta
    assert reobservations == []
    assert second_delta["has_more"] is False
    changed = {group["group_key"] for group in first_delta["clusters"] + second_delta["clusters"]}
    assert len(changed) == 10
    stale = service.split_changes(
        root, mode="delta", expected_revision=result["observed_change_set_id"],
        current_observed_change_set_id=current["observed_change_set_id"],
    )
    assert stale["success"] is False
    assert stale["restart_required"] is True


def test_more_than_256_changed_scopes_finish_across_server_pages(tmp_path, monkeypatch):
    import subprocess
    from pathlib import Path

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=tmp_path)

    git("init")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    names = [f"scope_{index:03d}.py" for index in range(270)]
    for index, name in enumerate(names):
        target = names[(index + 1) % len(names)].removesuffix(".py")
        (tmp_path / name).write_text(
            f"from {target} import value\n\ndef value():\n    return {index}\n",
            encoding="utf-8",
        )
    git("add", ".")
    git("commit", "-m", "base")
    for index, name in enumerate(names):
        target = names[(index + 1) % len(names)].removesuffix(".py")
        (tmp_path / name).write_text(
            f"from {target} import value\n\ndef value():\n    return {index + 1}\n",
            encoding="utf-8",
        )

    state_dir = tmp_path.parent / f"{tmp_path.name}-hub-state"
    database = state_dir / DATABASE_NAME
    create_schema(database)
    service = _service(state_dir, _GitEngine())
    from local_ai_hub import change_dependencies
    import local_ai_hub.service_repository as service_repository

    identity_trace = {"stored": {}, "mismatches": []}
    inside_stored_read = False
    original_snapshot_record_atoms = service_repository._snapshot_record_atoms
    original_snapshot_atoms_by_path = service_repository._snapshot_atoms_by_path

    def trace_snapshot_atoms_by_path(snapshot):
        atoms_by_path = original_snapshot_atoms_by_path(snapshot)
        if not inside_stored_read:
            for path, atoms in atoms_by_path.items():
                stored = identity_trace["stored"].get(path)
                if stored is not None and stored != sorted(atoms):
                    identity_trace["mismatches"].append({
                        "path": path, "stored": stored, "observed": sorted(atoms),
                    })
        return atoms_by_path

    def trace_snapshot_record_atoms(record):
        nonlocal inside_stored_read
        inside_stored_read = True
        try:
            atoms = original_snapshot_record_atoms(record)
        finally:
            inside_stored_read = False
        identity_trace["stored"][record["path"]] = sorted(atoms)
        return atoms

    monkeypatch.setattr(service_repository, "_snapshot_record_atoms", trace_snapshot_record_atoms)
    monkeypatch.setattr(service_repository, "_snapshot_atoms_by_path", trace_snapshot_atoms_by_path)

    def unexpected_import_graph(*_args, **_kwargs):
        raise AssertionError("an import-bearing snapshot must finalize its graph pagewise")

    monkeypatch.setattr(change_dependencies, "annotate_dependencies", unexpected_import_graph)
    root = str(Path(tmp_path).resolve())
    result = service.split_changes(root, mode="summary")
    assert result.get("success") is True, result
    assert result["git_visible_observation_complete"] is False
    assert len(result["clusters"]) == 8
    cursor = result.get("continuation_token")
    assert cursor
    initial_session = read_session(database, cursor=cursor, canonical_root=root)
    assert count_path_records(database, session_id=initial_session["session_id"]) == 270

    pages = 0
    while cursor:
        assert pages < 256, result
        result = service._continue_change_snapshot(root, cursor)
        pages += 1
        if result.get("success") is not True:
            assert result.get("retryable") is True, (
                f"page={pages}, error={result.get('error')}, "
                f"state={result.get('continuation_state')}, "
                f"identity_mismatches={identity_trace['mismatches'][-3:]}"
            )
            assert result.get("continuation_token")
            cursor = result["continuation_token"]
            continue
        assert result["success"] is True, (
            f"page={pages}, error={result.get('error')}, stale_reason={result.get('stale_reason')}, "
            f"state={result.get('continuation_state')}, identity_mismatches={identity_trace['mismatches'][-3:]}"
        )
        assert result["commit_ready"] is False
        cursor = result.get("continuation_token")
        if cursor:
            assert result["git_visible_observation_complete"] is False

    assert pages >= 2
    assert result["continuation_state"] == "finalized"
    assert result["inventory_file_count"] == 270
    assert result["total_files"] == 270
    assert result["git_visible_observation_complete"] is True, result.get("unavailable_patch_scopes")
    assert "candidate_order" not in result["dependency_plan"]
    assert result["dependency_plan"]["candidate_order_count"] == 270
    assert result["dependency_plan"]["observed_import_count"] > 0
    assert result["dependency_plan"]["coverage"]["complete"] is False
    assert result["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == []
    assert "workspace_package_dependency" in result["dependency_plan"]["coverage"]["unmodeled_edge_classes"]
    from local_ai_hub.change_snapshot_sessions import read_finalized_observation

    all_clusters = []
    for offset in range(0, 270, 8):
        page = read_finalized_observation(
            database, observation_id=result["observed_change_set_id"], canonical_root=root,
            offset=offset, limit=8,
        )
        assert page is not None
        all_clusters.extend(page["clusters"])
    assert len(all_clusters) == 270
    empty_atom_paths = [cluster["files"][0] for cluster in all_clusters if not cluster["changes"][0]["atoms"]]
    assert not empty_atom_paths, empty_atom_paths
    assert all(cluster["changes"][0]["atoms"] for cluster in all_clusters)
    assert all("dependency_component_keys" in cluster for cluster in all_clusters)


def test_thousand_file_dirty_snapshot_finishes_with_bounded_server_pages(tmp_path):
    import subprocess
    from pathlib import Path

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=tmp_path)

    git("init")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    names = [f"dirty_{index:04d}.txt" for index in range(1024)]
    for name in names:
        (tmp_path / name).write_text("before\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "base")
    for name in names:
        (tmp_path / name).write_text("after\n", encoding="utf-8")

    state_dir = tmp_path.parent / f"{tmp_path.name}-hub-state"
    database = state_dir / DATABASE_NAME
    create_schema(database)
    service = _service(state_dir, _GitEngine())
    root = str(Path(tmp_path).resolve())
    result = service.split_changes(root, mode="summary")
    assert result["success"] is True, result
    assert result["commit_ready"] is False
    assert len(result["clusters"]) == 8
    cursor = result.get("continuation_token")
    pages = 0
    while cursor:
        assert pages < 256
        result = service._continue_change_snapshot(root, cursor)
        pages += 1
        assert result["success"] is True, result
        assert result["commit_ready"] is False
        cursor = result.get("continuation_token")

    assert pages > 1
    assert result["continuation_state"] == "finalized"
    assert result["inventory_file_count"] == 1024
    assert result["git_visible_observation_complete"] is True
    from local_ai_hub.change_snapshot_sessions import read_finalized_observation

    observed = 0
    for offset in range(0, 1024, 8):
        page = read_finalized_observation(
            database, observation_id=result["observed_change_set_id"], canonical_root=root,
            offset=offset, limit=8,
        )
        assert page is not None
        observed += len(page["clusters"])
    assert observed == 1024


def test_python_import_snapshot_revalidates_patch_identity_across_pages(tmp_path):
    import subprocess
    from pathlib import Path

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=tmp_path)

    git("init")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    names = [f"module_{index:02d}.py" for index in range(10)]
    for index, name in enumerate(names):
        target = names[(index + 1) % len(names)].removesuffix(".py")
        (tmp_path / name).write_text(
            f"from {target} import value\n\ndef value():\n    return {index}\n",
            encoding="utf-8",
        )
    git("add", ".")
    git("commit", "-m", "base")
    for index, name in enumerate(names):
        target = names[(index + 1) % len(names)].removesuffix(".py")
        (tmp_path / name).write_text(
            f"from {target} import value\n\ndef value():\n    return {index + 1}\n",
            encoding="utf-8",
        )

    state_dir = tmp_path.parent / f"{tmp_path.name}-hub-state"
    database = state_dir / DATABASE_NAME
    create_schema(database)
    service = _service(state_dir, _GitEngine())
    root = str(Path(tmp_path).resolve())
    result = service.split_changes(root, mode="summary")
    for _ in range(32):
        cursor = result.get("continuation_token")
        if not cursor:
            break
        result = service._continue_change_snapshot(root, cursor)
        assert result.get("success") is True, result

    assert result["continuation_state"] == "finalized"
    assert result["git_visible_observation_complete"] is True
