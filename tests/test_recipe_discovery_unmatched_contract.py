import importlib.util
import json
from pathlib import Path

import pytest

from local_ai_hub.http_routes_post import build_recipe_discovery_response


def _cli_module():
    path = Path(__file__).resolve().parents[1] / "tools" / "recipe_discovery.py"
    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_contract", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("cuda,status", [(False, "unsupported"), (None, "unknown")])
def test_unmatched_cli_and_api_explain_inferred_backend_requirement(tmp_path, cuda, status):
    payload = {
        "role": "fast_code",
        "hardware": {
            "capabilities": {"cpu": True, "avx2": True, "cuda": cuda},
            "static_capabilities": {"cpu_isa_flags": ["avx2"]},
            "static_inventory": {"accelerators": {"gpus": [], "npus": []}},
            "available_resources": {"ram_mib": 16384},
        },
        "candidates": [{
            "id": "test-cuda", "model_id": "test-model", "backend_id": "llama_cpp:build:cuda",
            "qualification_status": "qualified", "roles": ["fast_code"], "requires": ["avx2"],
            "recipe": {"gpu_layers": 99, "context_tokens": 4096},
            "runtime_identity": {"id": "test-runtime"},
            "runtime_supported_parameters": ["context_tokens"],
            "experiment_options": [{"id": "short", "parameters": {"context_tokens": 2048}}],
        }],
    }
    request = tmp_path / "request.json"
    request.write_text(json.dumps(payload), encoding="utf-8")
    results = [_cli_module()._read_input(str(request)), build_recipe_discovery_response(payload)]
    for result in results:
        guidance = result["fallback_guidance"]
        row = guidance["candidates"][0]
        assert row["required_capabilities"] == {"avx2": "supported", "cuda": status}
        assert row["runtime_fingerprint"]["status"] == "not_observed"
        assert row["runtime_fingerprint"]["sha256"] is None
        assert row["optimization_options"][0]["parameters"] == {"context_tokens": 2048}
        assert row["runnable"] is False
        assert guidance["hardware_snapshot"]["static_inventory"]["accelerators"]["npus"] == []
        assert result["hardware_evidence"]["snapshot"] == payload["hardware"]
        assert "measure_repeated_baseline" in {step["action"] for step in guidance["next_steps"]}
        assert guidance["native_qualification_proven"] is False
        assert guidance["execution_authorized"] is False
