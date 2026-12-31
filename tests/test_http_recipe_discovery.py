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
