import json
import time
import pytest

from local_ai_hub import project_config, registered_plan_catalog as catalog
from local_ai_hub.operation_contracts import validate_operation_arguments
from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot


def test_catalog_rejects_directory_change_during_page_read(tmp_path, monkeypatch):
    from local_ai_hub.repo_plan.storage import RepoPlanStorage

    plans = tmp_path / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    plan = plans / "plan_a.plan.json"
    plan.write_text(json.dumps({"schema_version": 1, "id": "plan_a", "title": "Original",
                                "lifecycle": "active", "tasks": {}}), encoding="utf-8")
    original_read = RepoPlanStorage.read_catalog_plan_bytes

    def read_then_change(storage, relative):
        raw = original_read(storage, relative)
        plan.write_text(raw.decode("utf-8").replace("Original", "Changed and longer"), encoding="utf-8")
        return raw

    monkeypatch.setattr(RepoPlanStorage, "read_catalog_plan_bytes", read_then_change)
    with pytest.raises(catalog.CatalogChanged):
        catalog._root_catalog(str(tmp_path), deadline=time.monotonic() + 5, limit=10)


def test_catalog_rejects_incomplete_directory_recheck(tmp_path, monkeypatch):
    from local_ai_hub.repo_plan.storage import RepoPlanStorage

    plans = tmp_path / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    (plans / "plan_a.plan.json").write_text(json.dumps({
        "schema_version": 1, "id": "plan_a", "title": "Original",
        "lifecycle": "active", "tasks": {},
    }), encoding="utf-8")
    original_scan = RepoPlanStorage.catalog_plan_snapshot
    scans = 0

    def incomplete_second_scan(storage, *args, **kwargs):
        nonlocal scans
        scans += 1
        names, partial, revision = original_scan(storage, *args, **kwargs)
        return (names, True, None) if scans == 2 else (names, partial, revision)

    monkeypatch.setattr(RepoPlanStorage, "catalog_plan_snapshot", incomplete_second_scan)
    with pytest.raises(catalog.CatalogUnavailable):
        catalog._root_catalog(str(tmp_path), deadline=time.monotonic() + 5, limit=10)


def test_interrupted_directory_scan_is_not_a_stable_page(tmp_path, monkeypatch):
    from local_ai_hub.repo_plan.storage import RepoPlanStorage

    (tmp_path / ".local-ai-hub" / "plans").mkdir(parents=True)
    monkeypatch.setattr(RepoPlanStorage, "catalog_plan_snapshot",
                        lambda *_args, **_kwargs: (["plan_a.plan.json"], True, None))
    row, reads = catalog._root_catalog(str(tmp_path), deadline=time.monotonic() + 5, limit=10)
    assert row["state"] == "unknown" and row["partial"] and reads == 0
    with pytest.raises(catalog.CatalogUnavailable):
        catalog._root_catalog(str(tmp_path), deadline=time.monotonic() + 5, limit=10,
                              plan_offset=1, plan_revision="a" * 64)


def test_catalog_never_offers_a_differently_named_duplicate_on_another_page(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    plans = root / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    for i in range(25):
        plan_id = f"plan_{i:02}"
        (plans / f"{plan_id}.plan.json").write_text(json.dumps({
            "schema_version": 1, "id": plan_id, "title": plan_id, "lifecycle": "active", "tasks": {},
        }), encoding="utf-8")
    (plans / "z_duplicate.plan.json" ).write_text(json.dumps({
        "schema_version": 1, "id": "plan_00", "title": "Wrong file", "lifecycle": "active", "tasks": {},
    }), encoding="utf-8")
    snapshot = RegisteredProjectSnapshot(1, (RegisteredProjectRow(str(root), 1.),), True, "a" * 64)
    monkeypatch.setattr(catalog, "registered_project_roots", lambda *a, **k: snapshot)
    monkeypatch.setattr(project_config, "_git_common_dir", lambda _root: None)
    config = {"security": {"allowed_roots": [str(tmp_path)]}}
    _, first = catalog.build_plan_catalog(config, object())
    _, second = catalog.build_plan_catalog(config, object(), root_offset=first["next_root_offset"],
        registry_revision=first["registry_revision"], plan_offset=first["next_plan_offset"],
        plan_revision=first["next_plan_revision"])
    row = second["projects"][0]
    assert row["plans"] == [] and row["invalid_plan_count"] == 1 and row["partial"]


def test_catalog_preserves_unique_alternate_filename_but_rejects_ambiguous_ids(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    plans = root / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    for filename, plan_id in [("old_name", "plan_unique"), ("first", "plan_ambiguous"), ("second", "plan_ambiguous")]:
        (plans / f"{filename}.plan.json").write_text(json.dumps({
            "schema_version": 1, "id": plan_id, "title": filename, "lifecycle": "active", "tasks": {},
        }), encoding="utf-8")
    snapshot = RegisteredProjectSnapshot(1, (RegisteredProjectRow(str(root), 1.),), True, "a" * 64)
    monkeypatch.setattr(catalog, "registered_project_roots", lambda *a, **k: snapshot)
    monkeypatch.setattr(project_config, "_git_common_dir", lambda _root: None)
    status, result = catalog.build_plan_catalog({"security": {"allowed_roots": [str(tmp_path)]}}, object())
    row = result["projects"][0]
    assert status == 200 and [plan["id"] for plan in row["plans"]] == ["plan_unique"]
    assert row["invalid_plan_count"] == 2 and row["partial"]


def test_catalog_continues_inside_root_and_detects_directory_change(tmp_path, monkeypatch):
    roots = [tmp_path / "first", tmp_path / "second"]
    for root in roots:
        root.mkdir()
    plans = roots[0] / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    for i in range(31):
        (plans / f"plan_{i:02}.plan.json").write_text(json.dumps({
            "schema_version": 1, "id": f"plan_{i:02}", "title": f"Plan {i}",
            "lifecycle": "active", "tasks": {},
        }), encoding="utf-8")
    snapshot = RegisteredProjectSnapshot(2, tuple(RegisteredProjectRow(str(r), 1.) for r in roots), True, "a" * 64)
    monkeypatch.setattr(catalog, "registered_project_roots", lambda *a, **k: snapshot)
    monkeypatch.setattr(project_config, "_git_common_dir", lambda _root: None)
    config = {"security": {"allowed_roots": [str(tmp_path)]}}
    status, first = catalog.build_plan_catalog(config, object())
    assert status == 200 and first["next_root_offset"] == 0
    assert first["next_plan_offset"] == 25
    args = dict(root_offset=0, registry_revision=first["registry_revision"],
                plan_offset=first["next_plan_offset"], plan_revision=first["next_plan_revision"])
    status, second = catalog.build_plan_catalog(config, object(), **args)
    assert status == 200 and second["next_root_offset"] is None
    assert len(second["projects"][0]["plans"]) == 6
    assert second["projects"][1]["state"] == "loaded"
    ids = [p["id"] for page in (first, second) for row in page["projects"] for p in row["plans"]]
    assert len(ids) == len(set(ids)) == 31
    edited = plans / "plan_00.plan.json"
    edited.write_text(edited.read_text(encoding="utf-8").replace('"Plan 0"', '"Changed plan 0"'), encoding="utf-8")
    status, changed = catalog.build_plan_catalog(config, object(), **args)
    assert status == 409 and changed["error_code"] == "catalog_changed"
    (plans / "plan_00.plan.json").unlink()
    status, changed = catalog.build_plan_catalog(config, object(), **args)
    assert status == 409 and changed["error_code"] == "catalog_changed"


def test_catalog_budget_includes_alternate_name_index_reads(tmp_path, monkeypatch):
    roots = [tmp_path / "first", tmp_path / "second"]
    for root in roots:
        plans = root / ".local-ai-hub" / "plans"
        plans.mkdir(parents=True)
    for root, names in zip(roots, [("plan_a", "plan_b"), ("old_name", "plan_d", "plan_e")]):
        for name in names:
            plan_id = "plan_c" if name == "old_name" else name
            (root / ".local-ai-hub" / "plans" / f"{name}.plan.json").write_text(json.dumps({
                "schema_version": 1, "id": plan_id, "title": name, "lifecycle": "active", "tasks": {},
            }), encoding="utf-8")
    snapshot = RegisteredProjectSnapshot(2, tuple(RegisteredProjectRow(str(r), 1.) for r in roots), True, "a" * 64)
    monkeypatch.setattr(catalog, "registered_project_roots", lambda *a, **k: snapshot)
    monkeypatch.setattr(project_config, "_git_common_dir", lambda _root: None)
    monkeypatch.setattr(catalog, "CATALOG_PLAN_READ_BUDGET", 4)
    reads = []
    original = catalog.RepoPlanWorkspace
    def workspace(*args, **kwargs):
        ws = original(*args, **kwargs)
        read = ws.storage.read_catalog_plan_bytes
        def counted(path):
            reads.append(path)
            return read(path)
        ws.storage.read_catalog_plan_bytes = counted
        return ws
    monkeypatch.setattr(catalog, "RepoPlanWorkspace", workspace)
    config = {"security": {"allowed_roots": [str(tmp_path)]}}
    status, first = catalog.build_plan_catalog(config, object())
    assert status == 200 and len(reads) <= 4 and first["next_root_offset"] == 1
    reads.clear()
    status, second = catalog.build_plan_catalog(config, object(), root_offset=1, registry_revision="a" * 64)
    assert status == 200 and len(reads) <= 4
    ids = {p["id"] for p in second["projects"][0]["plans"]}
    assert second["next_plan_offset"] is not None
    reads.clear()
    status, third = catalog.build_plan_catalog(
        config, object(), root_offset=1, registry_revision="a" * 64,
        plan_offset=second["next_plan_offset"], plan_revision=second["next_plan_revision"],
    )
    assert status == 200 and len(reads) <= 4
    ids.update(p["id"] for p in third["projects"][0]["plans"])
    assert ids == {"plan_c", "plan_d", "plan_e"}


def test_unverified_alternate_filename_is_unknown_not_invalid(tmp_path, monkeypatch):
    plans = tmp_path / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    (plans / "old.plan.json").write_text(json.dumps({
        "schema_version": 1, "id": "plan_a", "title": "Fixture", "lifecycle": "active", "tasks": {},
    }), encoding="utf-8")
    monkeypatch.setattr(catalog, "_plan_name_index", lambda *args: None)
    row, _ = catalog._root_catalog(str(tmp_path.resolve()), deadline=time.monotonic() + 5, limit=10)
    assert row["partial"] and row["plans"] == []
    assert row["unreadable_plan_count"] == 1 and row["invalid_plan_count"] == 0


def test_catalog_continuation_contract_requires_both_revisions():
    args = {"action": "plan_catalog", "offset": 0, "state_revision": "a" * 64,
            "plan_offset": 25, "plan_revision": "b" * 64}
    assert validate_operation_arguments("local_ai_coord", "plan_catalog", args) is None
    assert validate_operation_arguments("local_ai_coord", "plan_catalog", {**args, "plan_revision": ""})
    assert validate_operation_arguments("local_ai_coord", "plan_catalog", {**args, "state_revision": ""})
    query = {"root_offset": ["0"], "registry_revision": ["a" * 64],
             "plan_offset": ["25"], "plan_revision": ["b" * 64]}
    assert catalog.plan_catalog_query(query) == (0, "a" * 64, 25, "b" * 64)


def test_catalog_continuation_reaches_http_client_and_mcp():
    from types import SimpleNamespace
    from unittest.mock import Mock, patch
    from urllib.parse import parse_qs, urlsplit
    from local_ai_hub.client import HubClient
    from local_ai_hub import mcp_server, mcp_tools_coord

    args = {"offset": 0, "state_revision": "a" * 64, "plan_offset": 25, "plan_revision": "b" * 64}
    client = HubClient.__new__(HubClient)
    with patch.object(client, "get", return_value={"success": True}) as get:
        assert client.coord("plan_catalog", **args)["success"]
        url = urlsplit(get.call_args.args[0])
        assert url.path == "/api/coord/plan-catalog"
        assert parse_qs(url.query) == {"root_offset": ["0"], "registry_revision": ["a" * 64],
                                      "plan_offset": ["25"], "plan_revision": ["b" * 64]}
    remote = Mock()
    remote.coord.return_value = {"success": True}
    with patch.object(mcp_server, "CLIENT", remote), patch.object(mcp_server, "FEATURES", SimpleNamespace(coord=True)):
        assert mcp_tools_coord.local_ai_coord(action="plan_catalog", **args)["success"]
    remote.coord.assert_called_once_with(action="plan_catalog", **args)
