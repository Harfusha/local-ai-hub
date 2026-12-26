import json

from local_ai_hub import project_config, registered_plan_catalog as catalog
from local_ai_hub.operation_contracts import validate_operation_arguments
from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot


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
