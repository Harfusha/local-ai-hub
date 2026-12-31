from local_ai_hub.recipe_discovery_alternatives import plan_discovery_alternatives
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def test_qualified_path_does_not_propose_new_installation():
    result = plan_discovery_alternatives({"baseline": {"candidate_id": "known"}}, [])
    assert result["status"] == "qualified_path_available"
    assert result["alternatives"] == []
    assert result["execution_authorized"] is False


def test_unknown_capabilities_do_not_become_runnable_alternatives():
    candidates = [
        {"id": "cpu", "model_id": "existing", "backend_id": "llama_cpp:rev:cpu",
         "artifact_provenance": [{"size_bytes": 100}], "recipe": {"threads": 4}},
        {"id": "gpu", "backend_id": "llama_cpp:rev:cuda"},
        {"id": "vk", "backend_id": "llama_cpp:rev:vulkan"},
        {"id": "other", "model_id": "other", "backend_id": "llama_cpp:rev:cpu",
         "artifact_provenance": [{"size_bytes": 10}]},
    ]
    plan = {"baseline": None, "rejected_candidates": [
        {"candidate_id": "cpu", "reasons": ["candidate_not_qualified"]},
        {"candidate_id": "gpu", "reasons": ["candidate_not_qualified", "missing_capability:cuda"]},
        {"candidate_id": "vk", "reasons": ["candidate_not_qualified"]},
        {"candidate_id": "other", "reasons": ["candidate_not_qualified"]},
    ]}
    result = plan_discovery_alternatives(plan, candidates, preferred_model_ids=("existing",))
    assert [row["candidate_id"] for row in result["alternatives"]] == ["cpu", "other"]
    assert [row["candidate_id"] for row in result["excluded"]] == ["gpu", "vk"]
    assert result["alternatives"][0]["resource_estimate"] == {
        "artifact_bytes": 100, "ram_bytes": None, "vram_bytes": None, "status": "artifact_size_only"}
    assert result["alternatives"][0]["documentation"]
    assert result["installation_authorized"] is False


def test_real_catalog_can_propose_cpu_qualification():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    candidates = selected_stock_recipe_candidates("embedding")
    plan = build_recipe_discovery_plan(hardware={"capabilities": {"cuda": False}, "static_capabilities": {"os": "windows", "architecture": "amd64"}},
                                       candidates=candidates, role="embedding")
    result = plan_discovery_alternatives(plan, candidates)
    assert result["status"] == "qualification_required"
    assert [row["candidate_id"] for row in result["alternatives"]] == ["nomic-notebook-cpu-batch8-t4"]
