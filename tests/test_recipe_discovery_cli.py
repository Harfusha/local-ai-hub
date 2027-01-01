from __future__ import annotations

import json
import io
import importlib.util
import subprocess
import sys
from pathlib import Path

from local_ai_hub.recipe_candidate_store import RecipeCandidateStore, TrustedRecipeEvidence


_ROOT = Path(__file__).resolve().parents[1]
_CLI = _ROOT / "tools" / "recipe_discovery.py"


def _run(*args: str, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_CLI), *args],
        cwd=_ROOT,
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
    )


def test_tune_plan_requires_explicit_policy_and_does_not_execute(tmp_path):
    payload = {
        "candidate": {"id": "test", "role": "embedding", "qualification_status": "candidate",
                      "model_identity": {"id": "model", "revision": "r", "sha256": "a" * 64},
                      "runtime_identity": {"id": "runtime", "version": "v", "closure_sha256": "b" * 64},
                      "capability_predicates": {"requires": ["avx2"]}, "recipe": {"threads": 4}},
        "spec": {"role": "embedding", "workload": {"suite_id": "suite", "data_sha256": "c" * 64},
                 "seed": 0, "methodology": {"id": "quality-v1", "retrieval_quality_metric": "recall_at_k",
                                           "retrieval_k": 1, "retrieval_query_count": 1}},
        "policy": {"quality_floor": 0.9, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1},
    }
    missing = _run("--tune-plan", "-", input_text=json.dumps(payload))
    assert missing.returncode != 0
    assert "--state-dir is required" in missing.stderr
    result = _run("--tune-plan", "-", "--state-dir", str(tmp_path), input_text=json.dumps(payload))
    assert result.returncode == 0, result.stderr
    tuning = json.loads(result.stdout)["tuning"]
    assert tuning["proposals"][0]["kind"] == "baseline"
    assert tuning["proposals"][0]["execution_authorized"] is False
    payload["policy"].pop("quality_floor")
    invalid = _run("--tune-plan", "-", "--state-dir", str(tmp_path), input_text=json.dumps(payload))
    assert invalid.returncode != 0
    assert "explicit policy" in invalid.stderr


def test_review_nomic_requires_explicit_policy_and_state_dir(tmp_path):
    missing = _run("--review-nomic", "-", input_text="{}")
    assert missing.returncode != 0
    assert "--state-dir is required" in missing.stderr
    invalid = _run("--review-nomic", "-", "--state-dir", str(tmp_path), input_text="{}")
    assert invalid.returncode != 0
    assert "explicit quality and duration limits" in invalid.stderr
    assert "--review-nomic" in _run("--help").stdout


def test_verify_staged_pack_requires_explicit_metadata_and_never_starts_runtime():
    result = _run("--verify-staged-pack", "-", input_text=json.dumps({"role": "embedding"}))
    assert result.returncode != 0
    assert "pack verification requires" in result.stderr
    help_result = _run("--help")
    assert "--verify-staged-pack" in help_result.stdout


def _publish_one_version(state_dir: Path) -> dict:
    candidate = {
        "id": "nomic-portable-test",
        "qualification_status": "qualified",
        "role": "embedding",
        "model_identity": {"id": "approved/nomic-embed", "revision": "rev-1", "sha256": "a" * 64},
        "runtime_identity": {"id": "cpu-runtime", "version": "1.0", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["avx2"], "min_ram_gib": 8},
        "recipe": {"threads": 4, "batch_size": 16},
    }
    model = candidate["model_identity"]
    runtime = candidate["runtime_identity"]
    measurement = {
        "measurement_id": "measurement-1",
        "experiment_id": "experiment-baseline-1",
        "candidate_id": candidate["id"],
        "model_id": model["id"],
        "model_revision": model["revision"],
        "model_sha256": model["sha256"],
        "runtime_id": runtime["id"],
        "runtime_version": runtime["version"],
        "runtime_sha256": runtime["closure_sha256"],
        "completed": True,
        "truncated": False,
        "fallback_used": False,
        "synthetic": False,
        "native_execution": True,
        "physical_device_placement": True,
        "cleanup_confirmed": True,
        "receipt_sha256": "c" * 64,
        "quality_score": 0.95,
        "duration_ms": 450,
    }
    return RecipeCandidateStore(state_dir).publish(
        candidate,
        TrustedRecipeEvidence._from_trusted_caller([measurement]),
    )


def test_bundle_qualified_stock_cli_requires_staging_authorization(tmp_path: Path):
    request = tmp_path / "request.json"
    request.write_text("{}", encoding="utf-8")
    result = _run(
        "--stage-bundle-qualified-stock-recipe", str(request),
        "--state-dir", str(tmp_path), "--config-path", str(tmp_path / "config.toml"),
    )

    assert result.returncode != 0
    assert "--authorize-staging is required" in result.stderr
    help_result = _run("--help")
    assert "--stage-bundle-qualified-stock-recipe" in help_result.stdout


def test_bundle_qualified_stock_cli_binds_route_and_dispatches_existing_stage_owner(tmp_path: Path, monkeypatch):
    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_bundle_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    from types import SimpleNamespace
    from local_ai_hub import (
        config, model_release_bundle, model_release_bundle_staging, model_release_bundle_stock_adapter,
    )

    bundle = object()
    config_snapshot = {"preprocessing": {"model": "model-1"}}
    preset = SimpleNamespace(preset_id="preset-1")
    route = {"model_filename": "model.gguf"}
    calls = {}
    monkeypatch.setattr(config, "load_config", lambda path: config_snapshot)
    monkeypatch.setattr(model_release_bundle, "current_hardware_fingerprint", lambda current: "a" * 64)
    monkeypatch.setattr(model_release_bundle_staging, "load_local_model_release_bundle",
                        lambda **kwargs: bundle)
    monkeypatch.setattr(model_release_bundle_stock_adapter, "current_stock_bundle_route",
                        lambda current, loaded, preset_id: (preset, route))

    def stage(loaded, **kwargs):
        calls.update(bundle=loaded, **kwargs)
        return {"activation_allowed": False}

    monkeypatch.setattr(model_release_bundle_stock_adapter, "stage_bound_stock_bundle", stage)
    request = tmp_path / "request.json"
    request.write_text(json.dumps({
        "bundle_manifest_path": str(tmp_path / "bundle.json"),
        "bundle_manifest_sha256": "b" * 64,
        "bundle_preset_id": "preset-1",
        "expected_plan_sha256": "c" * 64,
        "artifact_store_root": str(tmp_path / "store"),
        "model_root": str(tmp_path / "models"),
        "runtime_root": str(tmp_path / "runtime"),
    }), encoding="utf-8")

    result = cli._stage_bundle_qualified_stock_recipe(
        str(request), str(tmp_path / "config.toml"), str(tmp_path), [],
        staging_authorized=True, downloads_authorized=False,
    )

    assert result == {"activation_allowed": False}
    assert calls["bundle"] is bundle
    assert calls["preset_id"] == "preset-1"
    assert calls["hardware_fingerprint"] == "a" * 64
    assert calls["current_route"] is route
    assert calls["expected_plan_sha256"] == "c" * 64
    assert calls["staging_authorized"] is True
    assert calls["downloads_authorized"] is False


def test_prepare_bundle_cli_posts_only_explicitly_authorized_request(tmp_path, monkeypatch):
    import pytest
    import importlib.util
    from local_ai_hub import client as client_module

    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_prepare_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    calls = {}

    class Client:
        def __init__(self, *, config_path, auto_start):
            calls["config_path"] = config_path
            calls["auto_start"] = auto_start

        def post(self, path, payload, *, timeout):
            calls.update(path=path, payload=payload, timeout=timeout)
            return {"success": True, "activation_allowed": False}

        def close(self):
            calls["closed"] = True

    monkeypatch.setattr(client_module, "HubClient", Client)
    request = tmp_path / "request.json"
    request.write_text(json.dumps({
        "bundle_manifest_path": str(tmp_path / "bundle.json"),
        "bundle_manifest_sha256": "b" * 64,
        "bundle_preset_id": "preprocess-preset",
        "role": "preprocessing",
        "expected_plan_sha256": "c" * 64,
        "artifact_store_root": str(tmp_path / "store"),
        "model_root": "C:/AI/models",
        "runtime_root": str(tmp_path / "runtime"),
    }), encoding="utf-8")

    result = cli._prepare_bundle_qualified_stock_recipe(
        str(request), str(tmp_path / "config.toml"), str(tmp_path),
        staging_authorized=True, smoke_authorized=True, downloads_authorized=False,
        memory_limit_mib=1024,
    )

    assert result == {"success": True, "activation_allowed": False}
    assert calls["path"] == "/api/recipe-discovery"
    assert calls["auto_start"] is False
    assert calls["closed"] is True
    assert calls["payload"]["action"] == "prepare_bundle_qualified_stock_recipe"
    assert calls["payload"]["role"] == "preprocessing"
    assert calls["payload"]["confirm"] is True
    assert calls["payload"]["authorize_smoke"] is True
    assert calls["payload"]["authorize_downloads"] is False
    assert calls["payload"]["memory_limit_mib"] == 1024

    with pytest.raises(ValueError, match="qualified_preparation_smoke_authorization_required"):
        cli._prepare_bundle_qualified_stock_recipe(
            str(request), str(tmp_path / "config.toml"), str(tmp_path),
            staging_authorized=True, smoke_authorized=False, downloads_authorized=False,
            memory_limit_mib=1024,
        )


def test_prepare_bundle_cli_rejects_trust_override(tmp_path):
    import importlib.util
    import pytest

    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_prepare_trust_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)

    with pytest.raises(SystemExit) as error:
        cli.main([
            "--prepare-bundle-qualified-stock-recipe", str(tmp_path / "request.json"),
            "--state-dir", str(tmp_path), "--config-path", str(tmp_path / "config.toml"),
            "--authorize-staging", "--authorize-smoke", "--memory-limit-mib", "1024",
            "--trusted-public-key", "YQ==",
        ])
    assert error.value.code == 2


def test_stage_model_release_cli_rejects_unused_trust_override(tmp_path, capsys):
    import importlib.util
    import pytest

    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_stage_trust_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)

    with pytest.raises(SystemExit) as error:
        cli.main([
            "--stage-model-release-bundle", str(tmp_path / "request.json"),
            "--trusted-public-key", "YQ==",
        ])
    assert error.value.code == 2
    assert "--trusted-public-key is not valid with --stage-model-release-bundle" in capsys.readouterr().err


def test_cli_keeps_json_stdin_discovery_behavior():
    request = {
        "hardware": {"capabilities": {}, "available_resources": {"ram_gib": 4}},
        "candidates": [],
        "role": "embedding",
    }
    result = _run("--input", "-", input_text=json.dumps(request))

    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["baseline"] is None
    assert output["execution"]["performed"] is False


def test_cli_persists_unverified_experiment_attempt_and_reads_it_back(tmp_path):
    candidate = {
        "id": "new-cpu-recipe",
        "qualification_status": "candidate",
        "role": "embedding",
        "model_identity": {"id": "approved/nomic", "revision": "rev-1", "sha256": "a" * 64},
        "runtime_identity": {"id": "llama-cpu", "version": "b13584", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["avx2"]},
        "recipe": {"threads": 4},
    }
    request = {
        "candidate": candidate,
        "spec": {
            "workload": {"suite_id": "embedding-smoke-v1", "data_sha256": "c" * 64},
            "seed": 11,
            "methodology": {"id": "fixed-embedding-quality-v1"},
        },
    }
    input_path = tmp_path / "attempt.json"
    input_path.write_text(json.dumps(request), encoding="utf-8")

    recorded = _run("--record-attempt", str(input_path), "--state-dir", str(tmp_path))
    assert recorded.returncode == 0, recorded.stderr
    record = json.loads(recorded.stdout)["experiment"]
    assert record["status"] == "unverified_attempt"
    assert json.loads(recorded.stdout)["execution"] == {"performed": False, "activation_performed": False}

    loaded = _run("--get-attempt", record["experiment_id"], "--state-dir", str(tmp_path))
    assert loaded.returncode == 0, loaded.stderr
    assert json.loads(loaded.stdout)["experiment"]["record_id"] == record["record_id"]


def test_cli_auto_detects_hardware_when_json_omits_it(monkeypatch):
    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_under_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({
        "candidates": [], "role": "embedding"
    })))
    snapshot = {
        "capabilities": {"cpu": True}, "available_resources": {"ram_mib": 2048},
        "static_inventory": {}, "sample_provenance": {}, "unknowns": [],
    }

    result = cli._read_input("-", hardware_detector=lambda: snapshot)

    assert result["hardware_evidence"]["source"] == "local_detection"
    assert result["hardware_evidence"]["snapshot"] == snapshot
    assert result["execution"]["performed"] is False


def test_cli_forwards_attempt_ids_as_unverified_suppression_hints(monkeypatch):
    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_attempt_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    request = {
        "hardware": {"capabilities": {}, "available_resources": {"ram_mib": 8192}},
        "candidates": [{
            "id": "recipe-cpu", "model_id": "approved/model", "backend_id": "cpu",
            "roles": ["embedding"], "qualification_status": "qualified",
            "requires": [],
            "model_identity": {"id": "approved/model", "revision": "r1", "sha256": "a" * 64},
            "runtime_identity": {"id": "cpu-runtime", "version": "1", "closure_sha256": "b" * 64},
            "recipe": {"threads": 4}, "experiment_options": [{
                "id": "threads-8", "parameters": {"threads": 8}, "expected_gain": 0.1
            }],
        }],
        "role": "embedding",
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request)))
    initial = cli._read_input("-")
    experiment_id = initial["benchmark"]["schedule"][0]["experiment_id"]
    request["attempted_experiment_ids"] = [experiment_id]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request)))

    result = cli._read_input("-")

    assert result["attempt_history"] == {
        "source": "caller_supplied", "verified_receipts": False, "persistent": False,
        "store_read_succeeded": False, "stored_id_count": 0,
    }
    assert result["benchmark"]["schedule"][0]["status"] == "attempted_unqualified"


def test_cli_lists_empty_store_without_activation(tmp_path: Path):
    result = _run("--list-candidates", "--state-dir", str(tmp_path))

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "candidate_versions": [],
        "execution": {"activation_performed": False, "performed": False},
    }


def test_cli_lists_persisted_versions_unchanged(tmp_path: Path):
    expected = _publish_one_version(tmp_path)
    assert RecipeCandidateStore(tmp_path).list_persisted_experiment_ids() == ["experiment-baseline-1"]
    result = _run("--list-candidates", "--state-dir", str(tmp_path))

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["candidate_versions"] == [expected]


def test_cli_planning_reads_persisted_attempt_suppression_ids(tmp_path: Path, monkeypatch):
    _publish_one_version(tmp_path)
    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_store_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({
        "candidates": [], "role": "embedding"
    })))

    result = cli._read_input("-", state_dir=str(tmp_path))

    assert result["attempt_history"] == {
        "source": "local_store", "verified_receipts": False, "persistent": True,
        "store_read_succeeded": True, "stored_id_count": 1,
    }


def test_cli_discovery_binds_generated_schedule_to_portable_store(tmp_path: Path, monkeypatch):
    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_schedule_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    request = {
        "hardware": {"capabilities": {"avx2": True}, "available_resources": {"ram_gib": 16}},
        "role": "embedding",
        "benchmark_suite": {
            "suite_id": "embed-v1", "data_sha256": "c" * 64, "seed": 7,
            "methodology": {"id": "quality-latency-v1"}, "max_experiments": 2,
        },
        "candidates": [{
            "id": "recipe-cpu", "model_id": "approved/model@r1", "backend_id": "cpu@v1",
            "qualification_status": "candidate", "roles": ["embedding"], "requires": ["avx2"],
            "capability_predicates": {"requires": ["avx2"]},
            "model_identity": {"id": "approved/model", "revision": "r1", "sha256": "a" * 64},
            "runtime_identity": {"id": "cpu", "version": "v1", "closure_sha256": "b" * 64},
            "recipe": {"threads": 4}, "experiment_options": [
                {"id": "threads-8", "parameters": {"threads": 8}, "expected_gain": 0.1},
            ],
        }],
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request)))

    result = cli._read_input("-", state_dir=str(tmp_path))

    planned = result["experiment_schedule_plan"]
    assert planned["execution"]["performed"] is False
    assert [row["baseline"] for row in planned["results"]] == [True, False]
    assert [row["parameters"] for row in planned["results"]] == [{"threads": 4}, {"threads": 8}]


def test_cli_discovery_uses_selected_stock_catalog_without_caller_candidate_json(monkeypatch):
    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_catalog_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({
        "role": "embedding",
        "candidate_catalog": "selected_stock_models",
        "hardware": {"capabilities": {"cuda": True}, "available_resources": {"ram_gib": 32}},
    })))

    result = cli._read_input("-")

    assert result["discovery_next_steps"]["execution_authorized"] is False
    assert result["hardware_evidence"] == {
        "source": "caller_supplied", "verified_physical_device": False,
        "snapshot": {"capabilities": {"cuda": True}, "available_resources": {"ram_gib": 32}},
    }
    assert result["catalog_sources"]["catalog"] == "selected_stock_models"
    assert result["catalog_sources"]["availability_verified"] is False
    assert result["catalog_sources"]["activation_authorized"] is False
    assert {profile["candidate_id"] for profile in result["catalog_sources"]["profiles"]} == {
        "nomic-cuda-batch64-t2", "nomic-notebook-cpu-batch8-t4",
    }
    assert result["execution"]["performed"] is False


def test_cli_unmatched_stock_path_returns_actionable_candidate_evidence(monkeypatch):
    import local_ai_hub.selected_pack_installer as installer

    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_fallback_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    candidate = {
        "id": "cuda_candidate", "model_id": "approved/model",
        "backend_id": "llama_cpp:rev:cuda", "roles": ["embedding"],
        "qualification_status": "candidate", "requires": ["cuda"], "recipe": {"threads": 4},
        "runtime_identity": {"id": "llama.cpp", "version": "rev"},
        "artifact_set_sha256": "a" * 64, "runtime_distribution_manifest": {},
        "artifact_provenance": [], "runtime_supported_parameters": ["threads"],
        "experiment_options": [{
            "id": "threads-half", "parameters": {"threads": 2}, "expected_gain": 0,
            "risks": ["throughput_may_decrease"], "requires_approval": True,
        }],
    }
    hardware = {
        "capabilities": {"cuda": True, "avx2": True, "igpu": True, "npu": True, "openvino": True},
        "available_resources": {"ram_mib": 8192, "vram_mib": 2048, "disk_free_bytes": 64 * 1024**3},
        "static_inventory": {
            "os": "windows", "platform": "windows-x64", "architecture": "x86_64",
            "cpu": {"logical_threads": 8, "isa_flags": ["avx2"]},
            "accelerators": {
                "gpus": [{"inventory_index": 0, "kind": "igpu", "vendor": "intel",
                          "backend": "openvino", "architecture": "xe", "compute_capability": None,
                          "integrated": True, "shared_memory": True, "reported_memory_mib": 2048,
                          "memory_kind": "shared", "runtime_available": True,
                          "supported_operations": ["embedding"], "supported_precisions": ["fp16"],
                          "runtime_binding_verified": False}],
                "npus": [{"inventory_index": 0, "kind": "npu", "vendor": "intel",
                          "backend": "openvino", "architecture": "npu", "compute_capability": None,
                          "integrated": None, "shared_memory": True, "reported_memory_mib": None,
                          "memory_kind": "shared", "runtime_available": True,
                          "supported_operations": None, "supported_precisions": None,
                          "runtime_binding_verified": False}],
            },
        },
    }
    unknown_candidate = {
        **candidate, "id": "unknown_gpu_candidate", "requires": ["mystery_device"],
        "min_resources": {"npu_memory_mib": 1024},
    }
    monkeypatch.setattr(installer, "selected_stock_recipe_candidates", lambda role: [candidate, unknown_candidate])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({
        "candidate_catalog": "selected_stock_models", "hardware": hardware, "role": "embedding",
    })))

    result = cli._read_input("-")

    alternative = result["discovery_next_steps"]["alternatives"][0]
    assert result["hardware_evidence"]["snapshot"] == hardware
    assert alternative["runtime_fingerprint_evidence"]["confidence"] == "unknown"
    assert alternative["runtime_fingerprint_evidence"]["sha256"] is None
    assert alternative["next_actions"]
    assert result["execution"]["performed"] is False
    assert result["discovery_next_steps"]["execution_authorized"] is False
    gap = result["discovery_next_steps"]["capability_evidence_gaps"][0]
    assert gap["candidate_declaration"]["recipe"] == {"threads": 4}
    assert gap["missing_capabilities"] == ["mystery_device"]
    assert gap["missing_resources"] == ["npu_memory_mib"]
    assert gap["hardware_evidence"]["capability_status"]["cuda"] == "supported"
    assert gap["hardware_evidence"]["physical_device_verified"] is False
    assert gap["runtime_fingerprint_evidence"]["status"] == "not_observed"
    assert gap["optimization_plan"]["execution_authorized"] is False
    assert gap["optimization_plan"]["qualification_claimed"] is False
    assert gap["optimization_plan"]["supported_parameters"] == ["threads"]
    assert gap["optimization_plan"]["proposed_experiments"][0] == {
        "id": "threads-half", "parameters": {"threads": 2}, "expected_gain": 0,
        "expected_benefit": None, "risks": ["throughput_may_decrease"], "requires_approval": True,
        "evidence": "candidate_declared_unverified",
    }
    assert gap["optimization_plan"]["verification"]["source"] == "hub_recipe_discovery_benchmark_contract"
    assert gap["optimization_plan"]["verification"]["acceptance"] == [
        "quality_floor_met", "completed_without_truncation", "no_hidden_fallback", "stable_repeated_runs",
    ]


def test_cli_requires_explicit_state_directory_for_listing():
    result = _run("--list-candidates")

    assert result.returncode == 2
    assert "--state-dir is required with --list-candidates" in result.stderr


def test_cli_runtime_probe_requires_explicit_authorization(tmp_path):
    request = tmp_path / "request.json"
    request.write_text('{"probe_authorized":false}', encoding="utf-8")
    denied = _run("--probe-staged-runtime", str(request))
    assert denied.returncode == 2
    assert "explicit authorization" in denied.stderr


def test_cli_preview_requires_explicit_config_and_file_verification(tmp_path):
    missing = _run("--preview-nomic-config", "-")
    assert missing.returncode == 2
    assert "--state-dir and --config-path are required" in missing.stderr

    request = tmp_path / "request.json"
    request.write_text('{"verify_local_files":false}', encoding="utf-8")
    denied = _run("--preview-nomic-config", str(request), "--state-dir", str(tmp_path),
                  "--config-path", str(tmp_path / "config.toml"))
    assert denied.returncode == 2
    assert "explicit local file verification" in denied.stderr


def test_cli_rejects_relative_state_directory():
    result = _run("--list-candidates", "--state-dir", "relative-state")

    assert result.returncode == 2
    assert "--state-dir must be an absolute path" in result.stderr


def test_cli_inspects_task_qualification_as_untrusted_json():
    result = _run(
        "--inspect-task-qualification", "-",
        input_text=json.dumps({"candidate": {}, "spec": {}, "run": {"complete": True},
                              "qualification": {"passed": True, "cleanup_confirmed": True}}),
    )

    assert result.returncode == 0, result.stderr
    inspection = json.loads(result.stdout)["inspection"]
    assert inspection["status"] == "unverified_attempt"
    assert inspection["trusted_measurements"] == []
    assert inspection["evidence_origin_authenticated"] is False
    assert "cleanup_receipt_unattested" in inspection["reasons"]
    assert "live_task_measurement_missing" in inspection["reasons"]


def test_cli_writes_exact_task_qualification_adapter_json_to_output_file(tmp_path: Path):
    payload = json.dumps({
        "candidate": {},
        "spec": {},
        "run": {"complete": True},
        "qualification": {"passed": True, "cleanup_confirmed": True},
    })
    input_path = tmp_path / "qualification.json"
    output_path = tmp_path / "inspection.json"
    input_path.write_text(payload, encoding="utf-8")
    stdout_result = _run("--inspect-task-qualification", "-", input_text=payload)

    file_result = _run(
        "--inspect-task-qualification", str(input_path),
        "--output", str(output_path),
    )

    assert stdout_result.returncode == 0, stdout_result.stderr
    assert file_result.returncode == 0, file_result.stderr
    assert file_result.stdout == ""
    assert json.loads(output_path.read_text(encoding="utf-8")) == json.loads(stdout_result.stdout)


def test_cli_rejects_non_object_candidate_with_usage_error():
    result = _run(
        "--inspect-task-qualification", "-",
        input_text=json.dumps({"candidate": [], "spec": {}}),
    )

    assert result.returncode == 2
    assert "candidate and spec are required" in result.stderr


def test_vision_settings_cli_requires_configuration_and_state_paths(tmp_path: Path):
    request = tmp_path / "vision.json"
    request.write_text(json.dumps({"action": "preview"}), encoding="utf-8")

    result = _run("--vision-settings", str(request))

    assert result.returncode == 2
    assert "--state-dir and --config-path are required with --vision-settings" in result.stderr
