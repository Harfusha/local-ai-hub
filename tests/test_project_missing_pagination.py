"""Paginated project status must preserve missing and paused registrations."""

from local_ai_hub import mcp_server
from test_project_missing_root_security import _preprocessor, _status_surfaces


def test_missing_and_paused_roots_across_http_and_mcp_pages(tmp_path, monkeypatch):
    roots = [tmp_path / name for name in ("a", "b", "c", "d", "e", "f")]
    for root in roots:
        root.mkdir()
    paths = [str(root.resolve()) for root in roots]
    config, pre = _preprocessor(tmp_path, tmp_path)
    try:
        monkeypatch.setattr(pre, "_related_worktrees", lambda root: [])
        for path in reversed(paths):
            assert pre.register(path)["success"]
        for index in (1, 4):
            assert pre.pause(paths[index])["success"]
        # b stays paused on disk, e disappears while paused. Hide c between pages.
        for index in (0, 3, 4, 5):
            roots[index].rmdir()
        with pre._db_maintenance_lock:
            cleanup = pre._cleanup_deleted_projects_locked(prune_missing=False)
        assert cleanup["success"] and cleanup["pruned_count"] == 0
        visible = [paths[i] for i in (0, 1, 3, 4, 5)]
        config["security"]["allowed_roots"] = visible.copy()
        with _status_surfaces(monkeypatch, config, pre) as (_, client):
            revision = None
            for offset in range(0, len(visible), 2):
                url = f"/api/preprocess/projects?page=1&offset={offset}&limit=2"
                http = client.get(url + (f"&revision={revision}" if revision else ""))
                mcp = mcp_server.local_ai_repo(
                    action="preprocess_status", mode="all_projects", offset=offset, limit=2,
                    **({"expected_revision": revision} if revision else {}),
                )
                for page in (http, mcp):
                    assert page["success"], page
                    revision = revision or page["inventory_revision"]
                    assert page["inventory_revision"] == revision
                    assert page["registered_count"] == page["total_projects"] == len(visible)
                    assert page["offset"] == offset
                    assert page["next_offset"] == (offset + 2 if offset + 2 < len(visible) else None)
                    assert [row["root"] for row in page["projects"]] == visible[offset:offset + 2]
                    for row in page["projects"]:
                        paused = row["root"] in (paths[1], paths[4])
                        assert bool(row["paused"]) == paused
                        assert row["status"] == ("paused" if row["root"] == paths[1] else "missing")
    finally:
        pre.close()
