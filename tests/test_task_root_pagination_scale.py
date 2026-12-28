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
