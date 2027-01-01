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
def test_unmatched_cli_and_api_explain_inferred_backend_requirement(tmp_path, cuda, status, capsys):
    payload = {
        "role": "fast_code",
        "hardware": {
            "capabilities": {"cpu": True, "avx2": True, "cuda": cuda, "igpu": True, "npu": None},
            "static_capabilities": {"cpu_isa_flags": ["avx2"], "cpu_isa_status": {"avx2": True}},
            "static_inventory": {
                "gpu_count": 1, "npu_count": 1,
                "accelerators": {
                    "gpus": [{"kind": "igpu", "integrated": True, "reported_memory_mib": 2048,
                               "memory_kind": "shared"}],
                    "npus": [{"kind": "npu", "backend": "openvino", "runtime_available": None}],
                },
            },
            "available_resources": {"ram_mib": 16384, "vram_mib": 2048},
        },
        "candidates": [{
            "id": "test-cuda", "model_id": "test-model", "backend_id": "llama_cpp:build:cuda",
            "qualification_status": "qualified", "qualification_evidence": "receipt-v1", "roles": ["fast_code"], "requires": ["avx2"],
            "recipe": {"gpu_layers": 99, "context_tokens": 4096},
            "runtime_identity": {"id": "test-runtime"},
            "runtime_supported_parameters": ["context_tokens"],
            "experiment_options": [{"id": "short", "parameters": {"context_tokens": 2048},
                                    "expected_benefit": "lower memory use", "risks": ["lower context"]}],
        }],
    }
    request = tmp_path / "request.json"
    request.write_text(json.dumps(payload), encoding="utf-8")
    cli = _cli_module()
    assert cli.main(["--input", str(request)]) == 0
    cli_result = json.loads(capsys.readouterr().out)
    results = [cli_result, build_recipe_discovery_response(payload)]
    for result in results:
        guidance = result["fallback_guidance"]
        assert guidance["nearest_qualified_recipes"][0]["qualification_evidence"] == "receipt-v1"
        row = guidance["candidates"][0]
        assert row["required_capabilities"] == {"avx2": "supported", "cuda": status}
        assert row["runtime_fingerprint"]["status"] == "not_observed"
        assert row["runtime_fingerprint"]["sha256"] is None
        assert row["declared_runtime_parameters"] == ["context_tokens"]
        assert row["runtime_parameter_evidence"] == "candidate_declared_unverified"
        option = row["optimization_options"][0]
        assert option["parameters"] == {"context_tokens": 2048}
        assert option["expected_benefit"] == "lower memory use"
        assert option["risks"] == ["lower context"]
        assert option["evidence"] == "candidate_declared_unverified"
        assert option["requires_approval"] is True and option["runnable"] is False
        assert row["confidence"] == "unknown" and row["runnable"] is False
        assert guidance["status"] == "no_qualified_match"
        assert guidance["hardware_snapshot"]["static_capabilities"]["cpu_isa_flags"] == ["avx2"]
        assert guidance["hardware_snapshot"]["static_inventory"]["accelerators"]["gpus"][0]["kind"] == "igpu"
        assert guidance["hardware_snapshot"]["static_inventory"]["accelerators"]["npus"][0]["backend"] == "openvino"
        assert guidance["capability_status"]["cuda"] == status
        assert guidance["capability_status"]["npu"] == "unknown"
        assert guidance["available_resources"] == {"ram_mib": 16384, "vram_mib": 2048}
        assert guidance["native_qualification_proven"] is False
        assert guidance["execution_authorized"] is False
        assert {step["action"] for step in guidance["next_steps"]} >= {
            "verify_capability_and_runtime_evidence",
            "measure_available_resources",
            "rebuild_recipe_discovery_plan",
            "measure_repeated_baseline",
            "benchmark_supported_optimization_options",
        }
        assert guidance["available_resources"] == payload["hardware"]["available_resources"]
        assert guidance["hardware_snapshot"]["static_inventory"] == payload["hardware"]["static_inventory"]
        assert result["hardware_evidence"]["snapshot"] == payload["hardware"]
        steps = {step["action"]: step for step in guidance["next_steps"]}
        baseline = steps["measure_repeated_baseline"]
        assert "suite" in baseline and "metrics" in baseline and "measurement_method" in baseline
        assert steps["benchmark_supported_optimization_options"]["requires_approval"] is True
        assert guidance["native_qualification_proven"] is False
        assert guidance["execution_authorized"] is False


@pytest.mark.parametrize(
    "isa_sample,status",
    [({"avx512f": False}, "unsupported"), ({"avx512f": None}, "unknown"), ({"avx512f": 0}, "unknown")],
)
def test_detector_isa_status_reaches_unmatched_cli_and_api_guidance(tmp_path, isa_sample, status):
    from local_ai_hub.recipe_discovery_hardware import detect_recipe_discovery_hardware

    hardware = detect_recipe_discovery_hardware(
        hardware_detector=lambda *_args, **_kwargs: {
            "os": "darwin", "platform": "darwin", "arch": "x86_64",
            "cpu": {"logical_cores": 8}, "ram": {"total_gb": 32.0},
            "gpus": [], "npus": [],
        },
        memory_sampler=lambda: 8192,
        gpu_telemetry_sampler=lambda: {"available": False},
        cpu_isa_detector=lambda: isa_sample,
        installed_ram_sampler=lambda: 32 * 1024**3,
    )
    payload = {
        "role": "fast_code",
        "hardware": hardware,
        "candidates": [{
            "id": "test-avx512", "model_id": "test-model", "backend_id": "llama_cpp:build:cpu",
            "qualification_status": "qualified", "roles": ["fast_code"], "requires": ["avx512f"],
            "recipe": {"threads": 8, "context_tokens": 4096},
            "runtime_identity": {"id": "test-runtime"},
            "runtime_supported_parameters": ["context_tokens", "threads"],
            "experiment_options": [{"id": "lower-context", "parameters": {"context_tokens": 2048}}],
        }],
    }
    request = tmp_path / "request.json"
    request.write_text(json.dumps(payload), encoding="utf-8")
    results = [_cli_module()._read_input(str(request)), build_recipe_discovery_response(payload)]

    for result in results:
        guidance = result["fallback_guidance"]
        assert guidance["capability_status"]["avx512f"] == status
        assert "avx512f" in guidance["hardware_snapshot"]["static_capabilities"]["cpu_isa_status"]
        assert guidance["hardware_snapshot"]["static_capabilities"]["cpu_isa_status"].get("avx512f") is (
            False if status == "unsupported" else None
        )
        row = guidance["candidates"][0]
        assert row["required_capabilities"]["avx512f"] == status
        assert row["runtime_fingerprint"]["status"] == "not_observed"
        assert row["runnable"] is False
        assert guidance["native_qualification_proven"] is False
        assert guidance["execution_authorized"] is False
