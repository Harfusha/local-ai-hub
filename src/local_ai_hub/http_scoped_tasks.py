"""Repository-scoped task paging for the HTTP API."""
from __future__ import annotations

from typing import Any, Callable


def page_scoped_tasks(
    list_tasks: Callable[..., Any],
    matches: Callable[[Any], bool],
    *,
    status: Any,
    limit: int,
    offset: int,
    include_stale: bool,
    query: str,
    repo_root: str,
) -> dict[str, Any]:
    batch = list_tasks(
        status=status,
        limit=limit + 1,
        offset=offset,
        include_stale=include_stale,
        query=query,
        repo_root=repo_root,
    )
    tasks = [task for task in batch.tasks if matches(task)]
    result = tasks[:limit]
    return {
        "tasks": result,
        "next_offset": offset + len(result),
        "has_more": len(batch.tasks) > limit,
        "incomplete": batch.query_truncated,
        "total_count": batch.total_count,
        "active_count": batch.active_count,
    }
