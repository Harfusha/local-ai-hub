from types import SimpleNamespace

from local_ai_hub.change_snapshot_sessions import DATABASE_NAME, create_schema, create_session, read_session
from local_ai_hub.services import ServiceRepositoryMixin
from local_ai_hub.split_changes import _iter_snapshot_path_records
from tests.test_http_post_repository_analysis_baseline import _post, public_http_hub


def _capture_pages(root, database):
    create_schema(database)
    statuses = {"a.py": " M", "b.py": " M", "c.py": " M"}
    seed = {
        "success": True, "root": root, "total_files": len(statuses),
        "inventory_file_count": len(statuses), "cluster_count": len(statuses),
        "git_snapshot_metadata": {"git_dir": "gitdir"}, "snapshot_fingerprint": "f" * 64,
        "commit_ready": False, "git_visible_observation_complete": False,
    }
    _, cursor = create_session(
        database, canonical_root=root, worktree_id="gitdir", snapshot_fingerprint=seed["snapshot_fingerprint"],
        payload={"result": seed, "capture_page_limit": 1, "capture_page_ceiling": 1},
        path_records=_iter_snapshot_path_records(root, statuses, {}, {}, {}),
    )
    pages = []

    def observe(root, paths, *, path_scoped_inventory, cancel_event=None):
        assert path_scoped_inventory
        pages.append(paths)
        records = _iter_snapshot_path_records(root, {path: statuses[path] for path in paths}, {}, {}, {})
        return {
            **seed, "snapshot_fingerprint_scope": "selected_paths", "snapshot_fingerprint": "b" * 64,
            "clusters": [record["cluster"] for record in records],
        }

    return cursor, observe, statuses, pages


def test_split_changes_rejects_status_drift_between_capture_pages(tmp_path):
    root = str(tmp_path.resolve())
    database = tmp_path / DATABASE_NAME
    cursor, observe, statuses, pages = _capture_pages(root, database)
    service = ServiceRepositoryMixin()
    service.config = {"server": {"state_dir": str(tmp_path)}}
    service.deterministic = SimpleNamespace(split_changes=observe)
    first = service.split_changes(root, continuation_token=cursor)
    assert first["success"] is True
    next_cursor = first["continuation_token"]
    assert next_cursor != cursor
    assert read_session(database, cursor=next_cursor, canonical_root=root)["sequence"] == 1

    statuses["b.py"] = " D"
    second = service.split_changes(root, continuation_token=next_cursor)
    assert pages == [["a.py"], ["b.py"]]
    _assert_stale(second)


def test_http_split_changes_rejects_status_drift_between_capture_pages(public_http_hub, monkeypatch):
    base, app, directory = public_http_hub
    repo = directory / "repo"
    repo.mkdir()
    root = str(repo.resolve())
    database = directory / "state" / DATABASE_NAME
    cursor, observe, statuses, pages = _capture_pages(root, database)
    monkeypatch.setattr(app.services.deterministic, "split_changes", observe)

    def request(token):
        return _post(base, "/api/repo/split_changes", {"root": root, "continuation_token": token})

    code, first = request(cursor)
    assert code == 200 and first["success"] is True, first
    assert first["continuation_token"] != cursor
    statuses["b.py"] = " D"
    code, second = request(first["continuation_token"])
    assert pages == [["a.py"], ["b.py"]], second
    _assert_stale(second)
    assert code == 409, second


def _assert_stale(second):
    assert second["success"] is False
    assert second["terminal"] is True
    assert second["retryable"] is False
    assert second["stale_reason"] == "path_inventory_changed"
    assert second["restart_required"] is True
    assert second["commit_ready"] is False
    assert second["git_visible_observation_complete"] is False
    assert not second.get("continuation_token")
