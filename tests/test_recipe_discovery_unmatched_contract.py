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


def test_mcp_recipe_contract_advertises_benchmark_data():
    from local_ai_hub.operation_contracts import operation_contract

    request = operation_contract("local_ai_recipe_candidates")["properties"]["request"]["properties"]
    assert request["benchmark_data"] == {"type": "object"}


def test_prepares_grounded_suite_through_cli_and_api(tmp_path):
    import hashlib
    from local_ai_hub.recipe_discovery import prepare_benchmark_suite
    from local_ai_hub.recipe_preprocessing_benchmark import METHOD

    cases = [{"id": "one", "language": "cs", "source": "Alpha", "phase": "cold",
              "messages": [{"role": "user", "content": "Alpha"}], "expected": {"name": "Alpha"},
              "evidence": [{"start": 0, "end": 5, "quote": "Alpha", "field": "name"}]}]
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
    data = {"kind": "preprocessing", "suite_id": "heldout", "seed": 7, "quality_floor": 0.9,
            "cases": cases, "output_schema": schema}
    suite, profiles = prepare_benchmark_suite("preprocessing", data)
    raw = json.dumps({"cases": cases, "output_schema": schema}, sort_keys=True, ensure_ascii=False,
                     separators=(",", ":"), allow_nan=False).encode()
    assert suite["data_sha256"] == hashlib.sha256(raw).hexdigest()
    assert suite["methodology"] == {"id": METHOD}
    assert "gemma-cpu-short-4k" in profiles and "gemma-notebook-arc-ov-4096" not in profiles
    payload = {"role": "preprocessing", "candidate_catalog": "selected_stock_models",
               "hardware": {"capabilities": {}}, "benchmark_data": data}
    path = tmp_path / "request.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    cli = _cli_module()._read_input(str(path))
    api = build_recipe_discovery_response(payload, config={})
    assert cli["benchmark"]["suite"] == api["benchmark"]["suite"] == suite
    assert any("benchmark_profile_unsupported" in row["reasons"] for row in api["rejected_candidates"])
    with pytest.raises(ValueError, match="exclusive"):
        build_recipe_discovery_response({**payload, "benchmark_suite": suite}, config={})
    assert prepare_benchmark_suite("preprocessing", {**data, "max_experiments": 2})[0]["max_experiments"] == 2
    with pytest.raises(ValueError, match="limits_invalid"):
        prepare_benchmark_suite("preprocessing", {**data, "max_experiments": 0})
    with pytest.raises(ValueError, match="limits_invalid"):
        prepare_benchmark_suite("preprocessing", {**data, "seed": True})
    with pytest.raises(ValueError, match="role_mismatch"):
        prepare_benchmark_suite("embedding", data)


def test_prepares_exact_nomic_holdout_bytes():
    import hashlib
    from local_ai_hub.recipe_discovery import prepare_benchmark_suite

    documents = [{"document_id": f"{lang}-{i}", "text": f"{lang} document {i}", "language": lang}
                 for lang in ("cs", "en") for i in range(20)]
    ids = [row["document_id"] for row in documents]
    cases = [{"case_id": f"{lang}-{i}", "text": f"{lang} query {i}", "language": lang,
              "relevant_document_ids": [f"{lang}-{i}"],
              "judged_negative_document_ids": [item for item in ids if item != f"{lang}-{i}"]}
             for lang in ("cs", "en") for i in range(20)]
    dataset = {"schema": "embedding_retrieval_dataset.v1", "held_out": True, "operator_id": "test",
               "dataset_role": "holdout", "label_scope": "document", "documents": documents, "cases": cases}
    raw = json.dumps(dataset, ensure_ascii=False)
    data = {"kind": "nomic_cpu_embedding", "seed": 0, "quality_floor": 0.85, "dataset_json": raw}
    suite, profiles = prepare_benchmark_suite("embedding", data)
    assert suite["data_sha256"] == hashlib.sha256(raw.encode()).hexdigest()
    assert suite["methodology"] == {"id": "nomic-heldout-document-ndcg-v1"}
    assert profiles == {"nomic-notebook-cpu-batch8-t4"}
    with pytest.raises(ValueError):
        prepare_benchmark_suite("embedding", {**data, "dataset_json": "{}"})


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
