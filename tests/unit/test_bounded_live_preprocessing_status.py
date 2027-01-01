import time

import pytest

from local_ai_hub import preprocess_project_page as pages
from local_ai_hub.monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope


REVISION = "a" * 64


def page(offset, roots, total, revision=REVISION):
    rows = [{"root": root, "status": "queued", "step_activity": {"state": "idle"}}
            for root in roots]
    end = offset + len(rows)
    return {
        "success": True, "scope": "all_projects", "offset": offset,
        "next_offset": end if end < total else None, "total_projects": total,
        "registered_count": total, "invalid_count": 0, "inventory_revision": revision,
        "projects": rows, "activity_snapshot": {"state": "observed", "sampled_at": offset},
    }


@pytest.mark.parametrize(("count", "sampling"), [(100, "page"), (101, "sequential_pages")])
def test_reads_each_page_once_with_same_revision_and_deadline(monkeypatch, tmp_path, count, sampling):
    roots = [str(tmp_path / str(i)) for i in range(count)]
    calls = []

    def read(_preprocessor, *, config, offset, limit, revision):
        calls.append((offset, revision, current_deadline().deadline))
        return 200, page(offset, roots[offset:offset + limit], len(roots))

    monkeypatch.setattr(pages, "preprocessing_projects_page", read)
    deadline = time.monotonic() + 10
    with deadline_scope(MonotonicDeadline(deadline=deadline)):
        status, result = pages.bounded_live_preprocessing_status(
            object(), {"security": {"allowed_roots": []}}, deadline=deadline + 10
        )
    assert status == 200 and result["scope_complete"] is True
    assert [r["root"] for r in result["projects"]] == roots
    assert result["status_counts"] == {"queued": count}
    assert result["activity_snapshot"]["sampling_scope"] == sampling
    assert result["activity_snapshot"]["sampled_at"] == (0 if count == 100 else None)
    expected = [(0, None, deadline)]
    if count > 100:
        expected.append((100, REVISION, deadline))
    assert calls == expected


def test_changed_page_discards_partial_data_without_retry(monkeypatch, tmp_path):
    calls = []

    def read(_preprocessor, *, config, offset, limit, revision):
        calls.append(offset)
        if offset:
            return 409, {"error_code": "inventory_changed"}
        return 200, page(0, [str(tmp_path / str(i)) for i in range(8)], 9)

    monkeypatch.setattr(pages, "preprocessing_projects_page", read)
    status, result = pages.bounded_live_preprocessing_status(object(), {}, deadline=time.monotonic() + 5)
    assert calls == [0, 8]
    assert status == 409 and result["scope_complete"] is False
    assert result["projects"] == [] and result["error_code"] == "inventory_changed"


def test_expired_budget_never_reads(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("expired deadline must not read")

    monkeypatch.setattr(pages, "preprocessing_projects_page", forbidden)
    status, result = pages.bounded_live_preprocessing_status(object(), {}, deadline=time.monotonic() - 1)
    assert status == 503 and result["error_code"] == "inventory_deadline"
    assert result["scope_complete"] is False


def test_duplicate_root_across_pages_is_incomplete(monkeypatch, tmp_path):
    roots = [str(tmp_path / str(i)) for i in range(8)]

    def read(_preprocessor, *, config, offset, limit, revision):
        return 200, page(offset, roots if offset == 0 else roots[:1], 9)

    monkeypatch.setattr(pages, "preprocessing_projects_page", read)
    status, result = pages.bounded_live_preprocessing_status(object(), {}, deadline=time.monotonic() + 5)
    assert status == 409 and result["error_code"] == "duplicate_inventory_root"
    assert result["projects"] == [] and result["scope_complete"] is False
