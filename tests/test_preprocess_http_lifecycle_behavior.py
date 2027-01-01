"""Exercise the HTTP preprocessing lifecycle against isolated real storage."""

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from tests.test_preprocess_behavioral_bindings import indexed_project as indexed_project
from tests.test_http_route_operation_acceptance import running_http_hub as running_http_hub


def test_http_preprocess_lifecycle_and_project_projections(indexed_project):
    root, base, pre, _ = indexed_project

    def post(action):
        request = Request(base + "/api/preprocess", data=json.dumps({
            "action": action, "root": str(root),
        }).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=10) as response:
            result = json.load(response)
        assert result["success"] is True
        return result

    def get(path):
        with urlopen(base + path, timeout=10) as response:
            result = json.load(response)
        assert result["success"] is True
        return result

    post("register")
    assert pre._project_row(str(root)) is not None
    post("pause")
    status = get("/api/preprocess/status" + "?" + urlencode({"root": str(root)}))
    assert any(p["root"] == str(root) and p["paused"] for p in status["projects"]), status
    projects = get("/api/preprocess/projects" + "?page=1&offset=0&limit=10")
    assert any(p["root"] == str(root) and p["paused"] for p in projects["projects"])
    post("resume")
    status = get("/api/preprocess/status" + "?" + urlencode({"root": str(root)}))
    assert any(p["root"] == str(root) and not p["paused"] for p in status["projects"]), status
    post("unregister")
    assert pre._project_row(str(root)) is None


def test_http_registered_project_pages_keep_snapshot_roster_and_unknown_status(running_http_hub, monkeypatch, tmp_path):
    import sqlite3
    import time

    from local_ai_hub import preprocess_status
    from local_ai_hub.registered_project_snapshot import registered_project_roots

    base, app = running_http_hub
    roots = [tmp_path / name for name in ("page-root-a", "page-root-b", "page-root-c")]
    for root in roots:
        root.mkdir()
    registry_db = tmp_path / "registered-projects.sqlite3"
    with sqlite3.connect(registry_db) as connection:
        connection.execute("CREATE TABLE projects (root TEXT, registered_at REAL)")
        connection.executemany(
            "INSERT INTO projects(root, registered_at) VALUES (?, ?)",
            [(str(root), index + 1.0) for index, root in enumerate(roots)],
        )
    monkeypatch.setattr(
        app.preprocessor,
        "_read_connection",
        lambda *, deadline: sqlite3.connect(registry_db, timeout=1.0),
    )

    snapshot = registered_project_roots(app.preprocessor, deadline=time.monotonic() + 2)
    assert snapshot.complete and snapshot.revision is not None
    expected_roots = [row.root for row in snapshot.rows]
    assert all(str(root) in expected_roots for root in roots)
    unregistered = tmp_path / "not-registered"
    unregistered.mkdir()
    assert str(unregistered) not in expected_roots

    def derive(_preprocessor, *, selected_roots, **_kwargs):
        projects = []
        for root in selected_roots:
            unavailable = root == str(roots[1])
            projects.append({
                "root": root,
                "status": "unknown" if unavailable else "idle",
                "status_read_complete": not unavailable,
            })
        has_unknown = any(item["status"] == "unknown" for item in projects)
        return {
            "success": True,
            "status_read_complete": not has_unknown,
            "projects": projects,
            "status_counts": {"unknown": len(projects)} if has_unknown else {"idle": len(projects)},
            "queue_summary": {},
            "activity_snapshot": {"state": "unknown"},
        }

    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", derive)

    def get_page(offset, revision=None):
        query = {"page": 1, "offset": offset, "limit": 1}
        if revision is not None:
            query["revision"] = revision
        with urlopen(f"{base}/api/preprocess/projects?{urlencode(query)}", timeout=5) as response:
            return json.load(response)

    observed_roots = []
    first = get_page(0)
    revision = first["inventory_revision"]
    assert len(revision) == 64
    assert first["registered_count"] == snapshot.registered_count
    assert first["total_projects"] == len(snapshot.rows)
    assert first["next_offset"] == 1
    observed_roots.extend(item["root"] for item in first["projects"])

    page_by_root = {item["root"]: first for item in first["projects"]}
    offset = 1
    while True:
        result = get_page(offset, revision)
        assert result["inventory_revision"] == revision
        assert result["registered_count"] == snapshot.registered_count
        assert result["total_projects"] == len(snapshot.rows)
        observed_roots.extend(item["root"] for item in result["projects"])
        page_by_root.update({item["root"]: result for item in result["projects"]})
        if result["next_offset"] is None:
            break
        offset = result["next_offset"]

    assert observed_roots == expected_roots
    assert str(unregistered) not in observed_roots
    unavailable_page = page_by_root[str(roots[1])]
    unavailable = next(item for item in unavailable_page["projects"] if item["root"] == str(roots[1]))
    assert unavailable["status"] == "unknown"
    assert unavailable["status_read_complete"] is False
    assert unavailable_page["status_read_complete"] is False
    assert unavailable_page["status_counts"] == {"unknown": 1}
