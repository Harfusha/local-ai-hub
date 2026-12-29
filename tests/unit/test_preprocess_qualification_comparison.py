from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tools.compare_preprocess_qualifications import compare_runs
from local_ai_hub.model_capability_matrix import EXECUTION_IDENTITY_FIELDS
from local_ai_hub.preprocess_contract import FILE_CARD_OUTPUT_SCHEMA_ID, FILE_CARD_PROMPT_VERSION, FILE_CARD_SYSTEM


def report(model):
    identity = {key: key + "-value" for key in EXECUTION_IDENTITY_FIELDS}
    identity["model_digest"] = model
    return {
        "schema": "task_qualification_run.v1", "run_id": model,
        "complete": True, "identity_recheck": "matched", "measurement_mode": "live",
        "host_id": "host", "hardware_fingerprint": "hardware",
        "scope": {"task_kind": "preprocess", "purpose": "file_card", "domain": "code", "language": "en",
                  "prompt_contract_id": FILE_CARD_PROMPT_VERSION, "output_schema_id": FILE_CARD_OUTPUT_SCHEMA_ID,
                  "system": FILE_CARD_SYSTEM, "max_output_tokens": 128},
        "inventory": {**identity, "model": model}, "requested_case_count": 2,
        "cases": [
            {"id": f"case-{i}", "group": f"group-{i}", "source_hash": f"hash-{i}",
             "expected": {"purpose": "Returns a value"}, "output": {"purpose": "Returns a value"},
             "execution": identity, "measurement_kind": "live", "success": True,
             "transport_dispatches": {"status": "observed", "count": 1},
             "measurement": {"transport_success": True, "response_received": True},
             "source_shape_valid": True, "input_tokens": 64, "output_limit": 128, "num_ctx": 4096}
            for i in range(2)
        ],
        "host_measurements": [],
    }


@pytest.mark.parametrize("scenario,exit_code", [
    ("quality_only", 0), ("incomplete", 1), ("unknown", 1), ("malformed_output", 0),
])
def test_comparison_cli_serialized_reports(tmp_path, scenario, exit_code):
    baseline, candidate = report("baseline"), report("candidate")
    case = candidate["cases"][0]
    if scenario == "incomplete":
        candidate["complete"] = False
    elif scenario == "unknown":
        case.update(success=False, output=None, source_shape_valid=False)
        case["measurement"].update(outcome_unknown=True, transport_success=False, response_received=False)
    elif scenario == "malformed_output":
        case.update(output=None, source_shape_valid=False)
        case["measurement"].update(response_valid=False, structured_json_valid=False)

    paths = [tmp_path / "baseline run.json", tmp_path / "candidate run.json"]
    for path, data in zip(paths, (baseline, candidate)):
        path.write_text(json.dumps(data), encoding="utf-8")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, "-m", "tools.compare_preprocess_qualifications", *paths],
        cwd=root, env={**os.environ, "PYTHONPATH": str(root / "src")},
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == exit_code, result.stderr
    if exit_code:
        assert not result.stdout
        assert result.stderr.startswith("Comparison unavailable:")
        assert "Traceback" not in result.stderr
        assert ("complete live" if scenario == "incomplete" else "scored outcomes") in result.stderr
        return

    assert not result.stderr
    comparison = json.loads(result.stdout)
    assert comparison["quality_only"] is True
    assert comparison["activated"] is False
    assert comparison["operator_review_required"] is True
    assert comparison["candidate"]["metrics"]["case_count"] == 2
    assert ("quality_floor_not_met" in comparison["candidate"]["quality_reasons"]) == (scenario == "malformed_output")


def test_comparison_preserves_unqualified_status_and_workload():
    result = compare_runs(report("baseline"), report("candidate"))
    assert result["baseline"]["metrics"]["case_count"] == 2
    assert result["candidate"]["metrics"]["grounded_rate"] == 1
    assert result["activated"] is False
    assert result["operator_review_required"] is True
    assert result["quality_only"] is True
    assert result["candidate"]["host_measurements"] == []
    assert "minimum_case_count_not_met" in result["candidate"]["quality_reasons"]


@pytest.mark.parametrize("change", ["source", "expected", "host", "scope", "recheck", "execution"])
def test_comparison_rejects_mismatched_evidence(change):
    baseline, candidate = report("baseline"), report("candidate")
    if change == "source":
        candidate["cases"][0]["source_hash"] = "different"
    elif change == "expected":
        candidate["cases"][0]["expected"]["purpose"] = "Different"
    elif change == "host":
        candidate["hardware_fingerprint"] = "different"
    elif change == "scope":
        candidate["scope"]["purpose"] = "different"
    elif change == "recheck":
        candidate["identity_recheck"] = "changed"
    else:
        candidate["cases"][0]["execution"] = {}
    with pytest.raises(ValueError):
        compare_runs(baseline, candidate)


@pytest.mark.parametrize("field", ["input_tokens", "num_ctx", "output_limit", "allocated_context_tokens"])
def test_comparison_rejects_different_case_limits(field):
    candidate = report("candidate")
    candidate["cases"][0][field] = 8192
    with pytest.raises(ValueError, match="workload"):
        compare_runs(report("baseline"), candidate)


@pytest.mark.parametrize("field", [
    "input_tokens", "output_limit", "num_ctx", "requested_context_tokens", "allocated_context_tokens",
])
@pytest.mark.parametrize("value", [True, False, None, 0, -1, 128.0, "128"])
def test_comparison_rejects_identical_invalid_counts(field, value):
    run = report("baseline")
    run["cases"][0][field] = value
    with pytest.raises(ValueError, match="workload"):
        compare_runs(run, deepcopy(run))


@pytest.mark.parametrize("field", ["input_tokens", "output_limit", "num_ctx"])
def test_comparison_requires_producer_counts_even_without_measurements(field):
    run = report("baseline")
    del run["cases"][0][field]
    with pytest.raises(ValueError, match="workload"):
        compare_runs(run, deepcopy(run))


@pytest.mark.parametrize("value", [None, True, 63, 4097, 128.0, "128", 256])
def test_comparison_requires_producer_scope_budget(value):
    run = report("baseline")
    if value is None:
        del run["scope"]["max_output_tokens"]
    else:
        run["scope"]["max_output_tokens"] = value
    with pytest.raises(ValueError, match="workload"):
        compare_runs(run, deepcopy(run))


@pytest.mark.parametrize("missing", ["dispatch", "unknown", "empty", "no_transport", "no_response"])
@pytest.mark.parametrize("skipped", [(0, 1), (0, 0), (None, 0)])
def test_comparison_requires_evidence_for_every_scored_case(missing, skipped):
    baseline, candidate = report("baseline"), report("candidate")
    for run, index in zip((baseline, candidate), skipped):
        if index is None:
            continue
        case = run["cases"][index]
        if missing == "dispatch":
            del case["transport_dispatches"]
        elif missing == "unknown":
            case["measurement"]["outcome_unknown"] = True
        elif missing == "empty":
            case["measurement"] = {}
        elif missing == "no_transport":
            del case["measurement"]["transport_success"]
        else:
            del case["measurement"]["response_received"]
    with pytest.raises(ValueError, match="workload"):
        compare_runs(baseline, candidate)


def test_comparison_preserves_verified_malformed_quality_observation():
    candidate = report("candidate")
    candidate["cases"][0].update(output=None, source_shape_valid=False)
    result = compare_runs(report("baseline"), candidate)
    assert result["quality_only"] is True
    assert result["candidate"]["metrics"]["case_count"] == 2
    assert "quality_floor_not_met" in result["candidate"]["quality_reasons"]


def test_comparison_uses_case_ids_and_suite_version():
    candidate = report("candidate")
    candidate["cases"].reverse()
    assert compare_runs(report("baseline"), candidate)["activated"] is False
    candidate["suite_version"] = "2"
    with pytest.raises(ValueError, match="workload"):
        compare_runs(report("baseline"), candidate)


def test_comparison_accepts_equivalent_contexts_from_host_observations():
    baseline, candidate = measured_report("baseline"), measured_report("candidate")
    for case in candidate["cases"]:
        case["allocated_context_tokens"] = case["num_ctx"]
    result = compare_runs(baseline, candidate)
    assert result["candidate"]["host_measurements"][0]["sample_count"] == 2
    for case in candidate["cases"]:
        case["requested_context_tokens"] = case["num_ctx"]
    assert compare_runs(baseline, candidate)["activated"] is False
    candidate["cases"][0]["requested_context_tokens"] = 2048
    with pytest.raises(ValueError, match="workload"):
        compare_runs(baseline, candidate)


def measured_report(model, device="cpu:x64", state="warm", *, cold_index=None):
    from local_ai_hub.task_qualification import _host_observations

    run = report(model)
    kind, name = device.split(":")
    run["inventory"].update(device_kind=kind, host_id="host", runtime_version="1")
    run["hardware"] = {"gpus": [{"name": name}] if kind == "gpu" else []}
    for index, case in enumerate(run["cases"]):
        cold = state == "cold" or index == cold_index
        case["measurement"] = {
            **case["measurement"],
            "end_to_end_latency_ms": 10, "peak_ram_bytes": 100, "ram_budget_bytes": 500,
            "model_reuse_event": not cold, "model_load_event": cold, "observed_device_kind": kind,
            "vram_required_source": "loaded_model_details", "vram_required_bytes": 0,
        }
        if kind == "gpu":
            case["measurement"].update(gpu_name=name, peak_vram_scope="device_wide_sampled_during_inference",
                                       vram_required_bytes=32, peak_vram_bytes=64, vram_budget_bytes=256)
    run["host_measurements"] = _host_observations(
        run["cases"], run["inventory"], scope=run["scope"], gpu_names=(name,) if kind == "gpu" else (),
        receipt_id=f"task-eval-{model}", hardware_fingerprint=run["hardware_fingerprint"],
    )
    return run


@pytest.mark.parametrize("change", ["count", "simulated", "negative", "gpu", "sample_count", "peak"])
def test_comparison_rejects_inconsistent_observations(change):
    candidate = measured_report("candidate")
    row = candidate["host_measurements"][0]
    if change == "count":
        candidate["requested_case_count"] = 3
    elif change == "simulated":
        candidate["cases"][0]["measurement_kind"] = "simulation"
    elif change == "negative":
        row["p95_total_ms"] = -1
    elif change == "gpu":
        row.update(device="gpu:GPU", device_kind="gpu")
        candidate["inventory"].update(device="gpu:GPU", device_kind="gpu")
    elif change == "sample_count":
        row["sample_count"] = 1
    else:
        row["peak_ram_bytes"] = 99
    with pytest.raises(ValueError):
        compare_runs(deepcopy(candidate), candidate)


def test_comparison_pairs_actual_case_ids_in_matching_buckets():
    baseline = measured_report("baseline", cold_index=0)
    candidate = measured_report("candidate", cold_index=1)
    with pytest.raises(ValueError, match="placement"):
        compare_runs(baseline, candidate)
    gpu = compare_runs(measured_report("baseline", "gpu:GPU"), measured_report("candidate", "gpu:GPU"))
    assert gpu["quality_only"] is False
    assert gpu["candidate"]["host_measurements"][0]["case_ids"] == ["case-0", "case-1"]


def test_comparison_binds_placement_and_load_state():
    baseline = measured_report("baseline")
    candidate = measured_report("candidate")
    assert compare_runs(baseline, candidate)["activated"] is False
    unmeasured = measured_report("candidate")
    unmeasured["host_measurements"] = []
    for other in (measured_report("candidate", device="gpu:GPU"),
                  measured_report("candidate", state="cold"), unmeasured):
        with pytest.raises(ValueError, match="placement"):
            compare_runs(baseline, other)
    candidate["host_measurements"][0]["device"] = "gpu:GPU"
    with pytest.raises(ValueError, match="placement"):
        compare_runs(baseline, candidate)


def test_comparison_rejects_foreign_host_measurement():
    baseline, candidate = report("baseline"), report("candidate")
    measurement = {**deepcopy(candidate["inventory"]), "measured": True, "measurement_kind": "live",
                   "host_id": "foreign", "hardware_fingerprint": "hardware",
                   "qualification_receipt_id": "task-eval-candidate"}
    candidate["host_measurements"] = [measurement]
    with pytest.raises(ValueError, match="measurement identity"):
        compare_runs(baseline, candidate)
