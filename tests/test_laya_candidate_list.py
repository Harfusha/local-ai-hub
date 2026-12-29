from contextlib import closing
from types import SimpleNamespace

import pytest

from test_laya_candidates import _capture, candidate_env


def test_candidate_page_total_is_scoped_filtered_and_independent_of_cursor(candidate_env, tmp_path):
    repo, _, task_store, store = candidate_env
    other = tmp_path / "other"
    other.mkdir()
    tasks = {
        "task-1": task_store.get("task-1"),
        "task-2": SimpleNamespace(is_stale=False, task_id="task-2", context=SimpleNamespace(session_id="session-2")),
    }
    task_store.get = tasks.get

    def capture(root, index, task_id="task-1"):
        operation = _capture(state=f"private case {index}", task_id=task_id,
                             session_id=tasks[task_id].context.session_id)
        return store.handle(operation, root=str(root), task_store=task_store)["candidate_id"]

    def page(root=repo, **filters):
        return store.handle({"action": "list", "limit": 1, **filters}, root=str(root), task_store=task_store)

    ids = sorted(capture(repo, i) for i in range(3))
    capture(repo, 3, "task-2")
    foreign_id = capture(other, 4)
    with closing(store._connect(task_store)) as con:
        # Exercise candidate_id as a tie breaker, irrespective of clock precision.
        con.execute("UPDATE laya_candidates SET created_at=100")
        con.commit()
    assert page()["total_count"] == 4
    assert page(other)["total_count"] == 1
    with pytest.raises(ValueError, match="outside the authorized repository scope"):
        page(after_candidate_id=foreign_id)

    filters = {"task_id": "task-1", "status": "pending"}
    first = page(**filters)
    assert first["count"] == 1 and first["total_count"] == 3
    assert first["next_candidate_id"] == ids[0]
    assert set(first["candidates"][0]) == {
        "candidate_id", "task_id", "session_id", "group_id", "status", "created_at", "updated_at",
    }
    # A reviewed row must remain a usable cursor when it leaves the pending filter.
    store.handle({"action": "label", "candidate_id": ids[0], "target": "fast"},
                 root=str(repo), task_store=task_store)
    second = page(**filters, after_candidate_id=ids[0])
    assert second["total_count"] == 2 and second["next_candidate_id"] == ids[1]
    last = page(**filters, after_candidate_id=ids[1])
    assert last["count"] == 1 and last["total_count"] == 2
    assert last["candidates"][0]["candidate_id"] == ids[2]
    assert not last["has_more"] and last["next_candidate_id"] is None
    empty = page(**filters, after_candidate_id=ids[2])
    assert empty["count"] == 0 and empty["total_count"] == 2
    assert page(status="verified")["total_count"] == 1
    assert page(other, status="verified")["total_count"] == 0


@pytest.mark.parametrize("invalid", [[], {}, True])
def test_candidate_list_rejects_non_string_status(candidate_env, invalid):
    repo, _, task_store, store = candidate_env
    with pytest.raises(ValueError, match="candidate status invalid"):
        store.handle({"action": "list", "status": invalid}, root=str(repo), task_store=task_store)
