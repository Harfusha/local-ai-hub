from types import SimpleNamespace

from local_ai_hub.execution_admission import admit_transport, generation_boundary
from local_ai_hub.features import FeatureSet


def test_configured_capabilities_do_not_require_evaluation_receipts():
    features = FeatureSet({
        "features": {"tasks": True, "local_models": True, "repo": True, "vision": True},
        "ollama": {"enabled": True},
        "models": {
            "fast_code": "unmeasured:test", "heavy_code": "unmeasured:test",
            "reasoning": "unmeasured:test", "general": "unmeasured:test",
            "vision": "unmeasured-vision:test",
        },
        "_execution_manifest": {"tasks": {}, "capabilities": {}},
        "_assist_manifest": {"tasks": {}, "capabilities": {}},
    })
    status = features.capability_status()
    for kind in ("semantic_analysis", "repository_review", "cross_file_design",
                 "advisory_text", "code_generation", "vision", "bounded_assistance"):
        assert status[kind]["available"] is True
        assert status[kind]["state"] == "grey"


def test_unmeasured_model_transport_keeps_route_and_resource_checks():
    runtime = SimpleNamespace(config={})
    route = {"model": "unmeasured:test", "advisory_model": "unmeasured:test", "local_only": True}
    payload = {"model": "unmeasured:test", "prompt": "Return 12.", "options": {"num_ctx": 4096, "num_predict": 128}}
    with generation_boundary({}, "delegate:reasoning", route):
        assert admit_transport(runtime, "/api/generate", payload, provider="ollama") is None
        mismatch = admit_transport(runtime, "/api/generate", {**payload, "model": "other:test"}, provider="ollama")
        external = admit_transport(runtime, "/api/generate", payload, provider="external")
        overflow = admit_transport(
            runtime, "/api/generate", {**payload, "options": {"num_ctx": 64, "num_predict": 128}}, provider="ollama",
        )
    assert mismatch["error_code"] == "model_route_mismatch"
    assert external["error_code"] == "external_dispatch_not_allowed"
    assert overflow["error_code"] == "context_budget_exceeded"
