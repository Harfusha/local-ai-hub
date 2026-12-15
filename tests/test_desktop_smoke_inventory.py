from __future__ import annotations

from tools.desktop import VIEWS
from tools.desktop_smoke_inventory import (
    MODEL_INVENTORY_PATH,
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
    assert VIEWS["Search workspaces"] == WORKSPACES_PATH == "/api/rag/workspaces"
    assert fixture_route("/api/models") == "models"
    assert fixture_route("/api/models/resident") == "resident"
    assert fixture_route("/api/rag/workspaces?limit=100&offset=0") == "workspaces"
    assert fixture_route("/api/models/manage") is None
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


def test_fixture_only_serves_the_three_inventory_routes():
    responses, _ = build_inventory_fixture(_project_evidence())
    assert response_for_get("/api/models", responses)[0] == "models"
    assert response_for_get("/api/models/resident", responses)[0] == "resident"
    assert response_for_get("/api/rag/workspaces", responses)[0] == "workspaces"
    assert response_for_get("/api/preprocess/projects", responses) is None
    assert response_for_get("/api/telemetry/report?days=7", responses) is None
