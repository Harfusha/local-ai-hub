from __future__ import annotations

import pytest

from local_ai_hub.http_routes_post import build_recipe_discovery_response


def test_selected_model_catalog_stays_candidate_only_until_qualified():
    result = build_recipe_discovery_response({
        "candidate_catalog": "selected_stock_models",
        "hardware": {"capabilities": [], "available_resources": {"ram_gib": 16}},
        "role": "embedding",
    })

    assert result["schema"] == "hub-recipe-discovery-plan/1"
    assert result["compatible_candidates"] or result["rejected_candidates"]
    assert result["baseline"] is None or result["baseline"]["safe_fallback_eligible"] is False
    assert all("candidate_not_qualified" in row["reasons"] for row in result["rejected_candidates"])
    assert result["execution"]["performed"] is False


def test_selected_model_catalog_rejects_ambiguous_caller_candidates():
    with pytest.raises(ValueError, match="cannot be combined"):
        build_recipe_discovery_response({
            "candidate_catalog": "selected_stock_models",
            "candidates": [],
            "hardware": {"capabilities": []},
            "role": "embedding",
        })


def test_http_planner_detects_local_hardware_when_not_supplied(monkeypatch):
    from local_ai_hub import recipe_discovery_hardware

    snapshot = {
        "capabilities": {"cpu": True},
        "available_resources": {"ram_mib": 4096},
        "static_inventory": {"cpu": {"name": "fixture"}},
        "sample_provenance": {"static_inventory": {"source": "fixture"}},
        "unknowns": ["cpu.isa: unknown"],
    }
    monkeypatch.setattr(
        recipe_discovery_hardware, "detect_recipe_discovery_hardware", lambda: snapshot
    )

    result = build_recipe_discovery_response({"candidates": [], "role": "embedding"})

    assert result["hardware_evidence"] == {
        "source": "local_detection", "verified_physical_device": False, "snapshot": snapshot
    }
    assert result["hardware"]["static_capabilities"] == ["cpu"]
    assert result["execution"]["performed"] is False


def test_http_forwards_attempt_ids_only_as_unverified_suppression_hints(monkeypatch):
    import local_ai_hub.http_routes_post as routes
    monkeypatch.setattr(routes, "_persisted_recipe_experiment_ids", lambda: ([], True))
    request = {
        "hardware": {"capabilities": {}, "available_resources": {"ram_gib": 16}},
        "candidates": [{
            "id": "recipe-cpu", "model_id": "approved/model", "backend_id": "cpu-runtime",
            "roles": ["embedding"], "qualification_status": "qualified",
            "requires": [], "recipe": {"threads": 4},
            "experiment_options": [{
                "id": "threads-8", "parameters": {"threads": 8}, "expected_gain": 0.1
            }],
        }],
        "role": "embedding",
    }
    initial = build_recipe_discovery_response(request)
    experiment_id = initial["benchmark"]["schedule"][0]["experiment_id"]

    result = build_recipe_discovery_response({**request, "attempted_experiment_ids": [experiment_id]})

    assert result["attempt_history"] == {
        "source": "caller_supplied", "verified_receipts": False, "persistent": False,
        "store_read_succeeded": True, "stored_id_count": 0,
    }
    assert result["benchmark"]["schedule"][0]["status"] == "attempted_unqualified"
