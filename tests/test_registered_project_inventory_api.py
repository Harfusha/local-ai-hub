import sqlite3

from local_ai_hub import preprocess_project_page as page, preprocess_status


def test_registered_project_pages_preserve_roster_unavailable_status_and_reject_extra_rows(tmp_path, monkeypatch):
    roots = [tmp_path / name for name in ("registered-a", "registered-b", "registered-c")]
    for root in roots:
        root.mkdir()
    unregistered = tmp_path / "not-registered"
    unregistered.mkdir()

    database = tmp_path / "state.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE projects (root TEXT, registered_at REAL)")
        connection.executemany(
            "INSERT INTO projects(root, registered_at) VALUES (?, ?)",
            [(str(root), index + 1.0) for index, root in enumerate(roots)],
        )

    class TemporaryRegistry:
        def _read_connection(self, *, deadline):
            return sqlite3.connect(database, timeout=max(0.01, deadline))

    preprocessor = TemporaryRegistry()
    config = {"security": {}}
    projected = []

    def derive(_preprocessor, *, selected_roots, **_kwargs):
        projected.append(tuple(selected_roots))
        projects = []
        for root in selected_roots:
            if root == str(roots[1]):
                projects.append({"root": root, "status": "unknown", "status_read_complete": False})
            else:
                projects.append({"root": root, "status": "idle", "status_read_complete": True})
        return {
            "success": True,
            "status_read_complete": all(item["status_read_complete"] for item in projects),
            "projects": projects,
            "status_counts": {"unknown": 1} if any(item["status"] == "unknown" for item in projects) else {"idle": len(projects)},
            "queue_summary": {},
            "activity_snapshot": {"state": "unknown"},
        }

    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", derive)

    first_status, first = page.preprocessing_projects_page(
        preprocessor, config=config, offset=0, limit=1, revision=None
    )
    assert first_status == 200
    assert [item["root"] for item in first["projects"]] == [str(roots[0])]
    assert first["registered_count"] == 3
    assert first["total_projects"] == 3
    assert first["next_offset"] == 1
    revision = first["inventory_revision"]

    second_status, second = page.preprocessing_projects_page(
        preprocessor, config=config, offset=1, limit=1, revision=revision
    )
    assert second_status == 200
    assert [item["root"] for item in second["projects"]] == [str(roots[1])]
    assert second["projects"][0]["status"] == "unknown"
    assert second["projects"][0]["status_read_complete"] is False
    assert second["registered_count"] == 3
    assert second["total_projects"] == 3
    assert second["next_offset"] == 2

    third_status, third = page.preprocessing_projects_page(
        preprocessor, config=config, offset=2, limit=1, revision=revision
    )
    assert third_status == 200
    assert [item["root"] for item in third["projects"]] == [str(roots[2])]
    assert third["next_offset"] is None
    assert [root for batch in projected for root in batch] == [str(root) for root in roots]

    def derive_with_unregistered_row(_preprocessor, *, selected_roots, **_kwargs):
        return {
            "success": True,
            "status_read_complete": True,
            "projects": [
                {"root": root, "status": "idle", "status_read_complete": True}
                for root in (*selected_roots, str(unregistered))
            ],
            "status_counts": {"idle": len(selected_roots) + 1},
            "queue_summary": {},
            "activity_snapshot": {"state": "unknown"},
        }

    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", derive_with_unregistered_row)
    status, rejected = page.preprocessing_projects_page(
        preprocessor, config=config, offset=0, limit=1, revision=revision
    )
    assert status == 409
    assert rejected["error_code"] == "inventory_changed"
    assert str(unregistered) not in repr(rejected)
