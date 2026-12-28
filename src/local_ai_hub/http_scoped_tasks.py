"""Repository-scoped task paging for the HTTP API."""
from __future__ import annotations

from typing import Any, Callable
from concurrent.futures import Future
from threading import Lock


# Each entry is (running, next). Requests arriving after a read starts
# must not consume its result: a write may already have committed.
_page_lock = Lock()
_Page = dict[str, Any]
_PageKey = tuple[object, ...]
_pages: dict[_PageKey, tuple[Future[_Page], Future[_Page] | None]] = {}


def grouped_task_page(key: _PageKey, read: Callable[[], _Page]) -> _Page:
    with _page_lock:
        running, queued = _pages.get(key, (None, None))
        current: Future[_Page]
        if running is None:
            current = Future()
            _pages[key] = (current, None)
        elif queued is None:
            current = Future()
            _pages[key] = (running, current)
        else:
            current = queued
    if queued is not None:
        return current.result()
    if running is not None:
        # The previous reader promotes this group before waking us.
        # Its failure never replaces a fresh read.
        running.exception()
    try:
        page = read()
    except BaseException as exc:
        _finish_group(key)
        current.set_exception(exc)
        raise
    _finish_group(key)
    current.set_result(page)
    return page


def _finish_group(key: _PageKey) -> None:
    with _page_lock:
        _, queued = _pages.pop(key)
        if queued is not None:
            _pages[key] = (queued, None)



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
    scanned = batch.tasks[:limit]
    result = [task for task in scanned if matches(task)]
    return {
        "tasks": result,
        "next_offset": offset + len(scanned),
        "has_more": len(batch.tasks) > limit,
        "incomplete": batch.query_truncated,
        "total_count": batch.total_count,
        "active_count": batch.active_count,
    }
