"""Repository-scoped task pagination must filter before counting the page."""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from local_ai_hub.agent_tasks import TaskPage
from local_ai_hub.http_scoped_tasks import page_scoped_tasks


@dataclass
class Task:
    root: str
    name: str


class Store:
    def __init__(self, tasks):
        self.tasks = tasks

    def list_tasks(self, *, status, limit, offset, include_stale, query, repo_root):
        scoped = [task for task in self.tasks if task.root == repo_root]
        return TaskPage(tuple(scoped[offset:offset + limit]), total_count=len(scoped), active_count=0)


def page(store, root, limit, offset, **kwargs):
    return page_scoped_tasks(
        store.list_tasks, lambda task: task.root == root, status=None,
        limit=limit, offset=offset, include_stale=False, query="",
        repo_root=root,
        **kwargs,
    )


def test_root_is_filtered_before_pagination_and_offset():
    tasks = [Task("other", str(i)) for i in range(30)] + [
        Task("target", str(i)) for i in range(13)
    ]
    store = Store(tasks)
    a = page(store, "target", 5, 0)
    b = page(store, "target", 5, a["next_offset"])
    c = page(store, "target", 5, b["next_offset"])
    assert [item.name for item in a["tasks"]] == [str(i) for i in range(5)]
    assert [item.name for item in b["tasks"]] == [str(i) for i in range(5, 10)]
    assert [item.name for item in c["tasks"]] == [str(i) for i in range(10, 13)]
    assert a["has_more"] and b["has_more"]
    assert c["has_more"] is False
    assert c["incomplete"] is False
    assert a["total_count"] == 13 and a["active_count"] == 0


def test_scope_filter_advances_cursor_by_scanned_rows_not_visible_rows():
    tasks = [Task("other", str(i)) for i in range(6)] + [
        Task("target", str(i)) for i in range(4)
    ]

    def list_unscoped(*, status, limit, offset, include_stale, query, repo_root):
        # Model rows admitted by SQL identity filters but rejected by root revalidation.
        return TaskPage(tuple(tasks[offset:offset + limit]), total_count=len(tasks), active_count=0)

    first = page_scoped_tasks(
        list_unscoped, lambda task: task.root == "target", status=None,
        limit=5, offset=0, include_stale=False, query="", repo_root="target",
    )
    second = page_scoped_tasks(
        list_unscoped, lambda task: task.root == "target", status=None,
        limit=5, offset=first["next_offset"], include_stale=False, query="", repo_root="target",
    )

    assert first["tasks"] == []
    assert first["has_more"] is True
    assert first["next_offset"] == 5
    assert [task.name for task in second["tasks"]] == ["0", "1", "2", "3"]
    assert second["has_more"] is False
    assert second["next_offset"] == 10


def test_unavailable_root_can_finish_with_complete_empty_page():
    store = Store([Task("other", "one")])
    result = page(store, "target", 5, 0)
    assert result["tasks"] == []
    assert result["has_more"] is False
    assert result["incomplete"] is False
    assert result["total_count"] == 0


def test_repository_scope_does_not_fall_back_to_global_task_listing():
    def list_unscoped(*, status, limit, offset, include_stale, query):
        return TaskPage((Task("target", "private"),))

    with pytest.raises(TypeError, match="repo_root"):
        page_scoped_tasks(
            list_unscoped, lambda task: task.root == "target", status=None,
            limit=5, offset=0, include_stale=False, query="", repo_root="target",
        )
