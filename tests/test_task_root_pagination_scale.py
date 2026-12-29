"""Persisted mixed-project task pagination and bounded scan regression."""

from local_ai_hub import agent_task_core
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import TaskStore
from tests.agent_fixture_support import bootstrap_project, task_contract


def test_scoped_query_filters_before_scan_limit_and_pagination(tmp_path, monkeypatch):
    target, foreign = tmp_path / "target", tmp_path / "foreign"
    target_id = bootstrap_project(target)
    foreign_id = bootstrap_project(foreign)
    database = tmp_path / "agent.sqlite3"
    store = TaskStore(AgentStateStore(database, enabled=True))
    for root, project_id, count in ((target, target_id, 3), (foreign, foreign_id, 8)):
        for i in range(count):
            store.create(
                task_contract(f"needle {root.name} {i}"),
                ScopeContext(repository_id=project_id),
                task_id=f"{root.name}-{i}", actor="fixture", repo_root=str(root),
            )

    # Reopen persisted state. Foreign rows are newer than all target rows.
    reopened = TaskStore(AgentStateStore(database, enabled=True))
    monkeypatch.setattr(agent_task_core, "MAX_TASK_QUERY_SCAN_ROWS", 3)
    statements = []
    connect = agent_task_core.connect_sqlite

    def traced_connect(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(agent_task_core, "connect_sqlite", traced_connect)
    pages = [
        reopened.list_tasks(limit=1, offset=i, query="needle", repo_root=str(target),
                            include_stale=True)
        for i in range(3)
    ]
    assert {task.task_id for page in pages for task in page.tasks} == {
        "target-0", "target-1", "target-2"
    }
    assert all(not page.query_truncated for page in pages)
    assert not reopened.list_tasks(limit=1, offset=3, query="needle", repo_root=str(target),
                                   include_stale=True).tasks
    counts = [sql for sql in statements if "SELECT COUNT(1) FROM (" in sql]
    assert counts and all("LIMIT 4" in sql for sql in counts)

    # A wider project is explicitly reported as truncated at the scan bound.
    wide = reopened.list_tasks(limit=10, query="needle", repo_root=str(foreign),
                               include_stale=True)
    assert len(wide.tasks) == 3
    assert wide.query_truncated


def test_equal_timestamp_root_pages_survive_reopen(tmp_path, monkeypatch):
    from unittest.mock import Mock

    roots = [tmp_path / name for name in ("alpha", "beta")]
    projects = {root: bootstrap_project(root) for root in roots}
    database = tmp_path / "mixed.sqlite3"
    store = TaskStore(AgentStateStore(database, enabled=True))
    timestamp = 1_800_000_000.0
    with monkeypatch.context() as patch:
        clock = Mock(wraps=agent_task_core.time)
        clock.time.return_value = timestamp
        patch.setattr(agent_task_core, "time", clock)
        for index in (2, 4, 1, 0, 3):
            for root in roots:
                store.create(
                    task_contract(f"needle {index}" if index != 2 else "unrelated"),
                    ScopeContext(repository_id=projects[root]),
                    task_id=f"task-{index}-{root.name}", actor="fixture", repo_root=str(root),
                )

    monkeypatch.setattr(agent_task_core, "MAX_TASK_QUERY_SCAN_ROWS", 5)
    for root in roots:
        for query, expected in ((None, [4, 3, 2, 1, 0]), ("needle", [4, 3, 1, 0])):
            reader = store
            for offset in (0, 2, 4, 6):
                if offset == 2:
                    reader = TaskStore(AgentStateStore(database, enabled=True))
                page = reader.list_tasks(
                    repo_root=str(root), query=query, limit=2, offset=offset,
                    include_counts=True, include_stale=True,
                )
                assert page.total_count == 5
                assert page.active_count == 0
                assert not page.query_truncated
                assert [task.task_id for task in page.tasks] == [
                    f"task-{index}-{root.name}" for index in expected[offset:offset + 2]
                ]
                assert all(task.updated_at == timestamp for task in page.tasks)


def test_reopen_repairs_only_damaged_search_grams(tmp_path, monkeypatch):
    from contextlib import closing

    root = tmp_path / "project"
    project_id = bootstrap_project(root)
    database = tmp_path / "tasks.sqlite3"
    writer = TaskStore(AgentStateStore(database, enabled=True))
    for task_id in ("intact", "damaged"):
        writer.create(
            task_contract(f"needle {task_id}"), ScopeContext(repository_id=project_id),
            task_id=task_id, actor="fixture", repo_root=str(root),
        )

    with closing(agent_task_core.connect_sqlite(database)) as con:
        removed = con.execute("DELETE FROM agent_task_search_grams WHERE task_id = 'damaged'")
        assert removed.rowcount > 0
        con.commit()

    parsed = []
    original = TaskStore._searchable_task_fields

    def track(task_id, *args, **kwargs):
        parsed.append(task_id)
        return original(task_id, *args, **kwargs)

    monkeypatch.setattr(TaskStore, "_searchable_task_fields", staticmethod(track))
    for _ in range(2):
        reader = TaskStore(AgentStateStore(database, enabled=True))
        reader._init_projection_table()
        assert parsed == ["damaged"]
        with closing(agent_task_core.connect_sqlite(database)) as con:
            count = con.execute(
                "SELECT COUNT(*) FROM agent_task_search_grams WHERE task_id = 'damaged'"
            ).fetchone()[0]
            assert count == removed.rowcount

    # Query-time matching has separate parsing costs from startup backfill.
    page = reader.list_tasks(repo_root=str(root), query="needle", include_stale=True)
    assert {task.task_id for task in page.tasks} == {"intact", "damaged"}
