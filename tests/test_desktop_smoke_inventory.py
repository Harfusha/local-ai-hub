from __future__ import annotations

from tools.desktop import VIEWS
from tools.desktop_smoke_inventory import (
    MODEL_INVENTORY_PATH,
    OLLAMA_MANAGEMENT_PATH,
    RESIDENT_INVENTORY_PATH,
    WORKSPACES_PATH,
    build_inventory_fixture,
    fixture_route,
    response_for_get,
)


def _project_evidence():
    groups = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota", "kappa"]
    names = ["Shared", "Shared", "Project 03", "Project 04", "Project 05", "Project 06",
             "Project 07", "Project 08", "Project 09", "Project 10"]
    return {"projects": [
        {"group": group, "name": name, "root": f"C:/smoke/projects/{group}/{name}"}
        for group, name in zip(groups, names, strict=True)
    ]}


def test_fixture_route_mapping_matches_the_desktop_bridge_views():
    assert VIEWS["Model inventory"] == MODEL_INVENTORY_PATH == "/api/models"
    assert VIEWS["Resident inventory"] == RESIDENT_INVENTORY_PATH == "/api/models/resident"
    assert OLLAMA_MANAGEMENT_PATH == "/api/models/manage"
    assert VIEWS["Search workspaces"] == WORKSPACES_PATH == "/api/rag/workspaces"
    assert fixture_route("/api/models") == "models"
    assert fixture_route("/api/models/resident") == "resident"
    assert fixture_route(OLLAMA_MANAGEMENT_PATH) == "ollama_management"
    assert fixture_route("/api/rag/workspaces?limit=100&offset=0") == "workspaces"
    assert fixture_route("/api/logs/tail") is None


def test_synthetic_model_inventories_include_tags_missing_digests_and_one_resident():
    responses, evidence = build_inventory_fixture(_project_evidence())
    names = [item["id"] for item in responses["models"]["data"]]
    expected = evidence["expected"]
    assert len(names) == 13
    assert len(names[:10]) == expected["short_tag_count"] == 10
    assert names[10:] == expected["long_similar_tag_group"]
    assert expected["missing_digest_names"]
    assert len(responses["resident"]["loaded_model_details"]) == 1
    assert responses["resident"]["loaded_model_details"][0]["name"] == expected["resident_name"]
    assert responses["models"]["fixture_provenance"] == responses["resident"]["fixture_provenance"]


def test_ollama_management_get_uses_the_same_synthetic_models_without_host_fallback():
    responses, evidence = build_inventory_fixture(_project_evidence())
    route, payload = response_for_get(OLLAMA_MANAGEMENT_PATH, responses)
    expected_names = evidence["expected"]["ollama_management_model_names"]
    assert route == "ollama_management"
    assert payload["success"] is True
    assert [row["name"] for row in payload["models"]] == expected_names
    assert len(expected_names) == 13
    assert payload["count"] == 13
    assert payload["running_status_available"] is True
    assert all(row["synthetic_fixture"] is True for row in payload["models"])
    assert payload["fixture_provenance"] == responses["models"]["fixture_provenance"]


def test_synthetic_workspace_inventory_uses_seeded_roots_and_keeps_orphan_unregistered():
    responses, evidence = build_inventory_fixture(_project_evidence())
    payload = response_for_get("/api/rag/workspaces?limit=100&offset=0", responses)[1]
    rows = payload["workspaces"]
    expected = evidence["expected"]
    registered = rows[:10]
    orphan = rows[10]
    assert payload["total"] == expected["workspace_count"] == 11
    assert [row["root"] for row in registered] == [item["root"] for item in _project_evidence()["projects"]]
    assert [row["project"] for row in registered[:2]] == ["Shared", "Shared"]
    assert [row["root"] for row in registered[:2]] == expected["same_name_roots"]
    assert orphan["workspace_id"] == expected["orphan_workspace_id"]
    assert orphan["registration_status"] == "unregistered"
    assert "root" not in orphan and "root_available" not in orphan
    assert all(not any(key in row for key in ("last_verified_at", "verified_at", "last_verification_at")) for row in rows)


def test_fixture_only_serves_the_inventory_routes():
    responses, _ = build_inventory_fixture(_project_evidence())
    assert response_for_get("/api/models", responses)[0] == "models"
    assert response_for_get("/api/models/resident", responses)[0] == "resident"
    assert response_for_get(OLLAMA_MANAGEMENT_PATH, responses)[0] == "ollama_management"
    assert response_for_get("/api/rag/workspaces", responses)[0] == "workspaces"
    assert response_for_get("/api/preprocess/projects", responses) is None
    assert response_for_get("/api/telemetry/report?days=7", responses) is None


def test_three_passive_tray_snapshots_do_not_count_resources_or_leak_active_requests(tmp_path):
    from local_ai_hub import http_server
    from tools import desktop, desktop_smoke
    from tools.desktop import HubControl
    from tools.desktop_dispatch import dispatch

    fixture_evidence = {}
    with desktop_smoke.isolated_hub(
        tmp_path, health=True, projects=True, inventory_fixture=True, evidence=fixture_evidence,
    ) as (config, _ready, _url, _observed):
        app = http_server.APP
        assert app is not None
        control = HubControl(str(config))

        manual = control.read("Tray resources")
        assert manual.get("success") is True

        def resource_endpoint_calls():
            stats = control.read("Endpoint analytics")
            assert stats.get("success") is True
            row = next(
                (item for item in stats["items"]
                 if item.get("type") == "endpoint" and item.get("name") == "/api/desktop/resources"),
                None,
            )
            return 0 if row is None else row["calls"]

        manual_calls = resource_endpoint_calls()
        assert manual_calls >= 1

        for _ in range(3):
            snapshot = dispatch(desktop, control, {"op": "tray_snapshot", "args": {}})
            assert snapshot["resources"].get("success") is True
            assert app.telemetry.realtime_summary(light=True)["active_request_count"] == 0

        assert resource_endpoint_calls() == manual_calls
