"""Synthetic records verify report arithmetic; they are not live evidence."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import socket

import pytest

from local_ai_hub.caller_outcome_evaluation import (
    RECORD_SCHEMA, SCOPE_HASHES, evaluate_caller_outcomes, load_bounded_json,
)
from local_ai_hub.model_capability_matrix import resolve_execution_manifest
from tests.capability_evidence_support import config, evidence
from tools.evaluate_caller_outcomes import main


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def record(*, case="case-1", trial="1", variant="agent_only", preference="adaptive"):
    run_id = f"{case}:{trial}:{variant}:{preference}"
    return {
        "run_id": run_id, "pair_id": f"{case}:{trial}", "case_id": case,
        "arm": "agent_only" if variant == "agent_only" else "hub_assisted",
        "variant": variant, "preference": preference, "measurement_kind": "live",
        "scope": {
            **{field: digest(field) for field in SCOPE_HASHES},
            "goal_sha256": digest(f"goal:{case}"), "input_sha256": digest(f"input:{case}"),
            "cache_state_sha256": digest(f"cache:{case}:{trial}"),
            "host_id": "test-host", "cache_state": "cold",
        },
        "raw_evidence": {"ref": f"test-only://{run_id}", "sha256": digest(run_id)},
        "review": {"method": "independent_review", "reviewer_ref": "test-reviewer", "evidence_ref": f"test-review://{run_id}"},
        "outcome": {"final_correctness": True, "coverage": 1, "interventions": 0,
                    "wall_time_ms": 100, "downstream_corrections": 0, "failures": 0},
        "cloud_usage": {"source": "provider_reported", "measurement_ref": f"test-usage://{run_id}",
                        "provider": "test-provider", "model": "same-caller-model",
                        "input_tokens": 500, "output_tokens": 100, "cached_input_tokens": 200,
                        "cache_write_input_tokens": 100, "cost_usd": .01},
        "local_usage": {"source": "measured", "measurement_ref": f"test-local://{run_id}",
                        "model_calls": 0, "input_tokens": 0, "output_tokens": 0,
                        "cpu_time_ms": 40, "gpu_time_ms": 0, "peak_ram_bytes": 1000,
                        "peak_vram_bytes": 0, "energy_joules": .1},
    }


def bundle(*rows):
    return {"schema": RECORD_SCHEMA, "records": list(rows or (record(), record(variant="hub")))}


def comparison(report):
    return report["groups"][0]["comparisons_to_agent_only"][0]


def test_local_receipts_bind_hashes_and_all_record_fields(tmp_path):
    from local_ai_hub.caller_outcome_evaluation import RECEIPT_SCHEMA

    data = bundle()
    for index, row in enumerate(data["records"]):
        receipt = {"schema": RECEIPT_SCHEMA, "record": {key: value for key, value in row.items() if key != "raw_evidence"}}
        raw = json.dumps(receipt, sort_keys=True).encode()
        path = tmp_path / f"run-{index}.json"
        path.write_bytes(raw)
        row["raw_evidence"] = {"ref": path.name, "sha256": hashlib.sha256(raw).hexdigest()}
    report = evaluate_caller_outcomes(data, evidence_root=tmp_path)
    assert report["local_receipt_verification"]["receipt_count"] == 2
    assert report["local_receipt_verification"]["origin_authenticated"] is False
    data["records"][1]["outcome"]["wall_time_ms"] = 42
    with pytest.raises(ValueError, match="record mismatch"):
        evaluate_caller_outcomes(data, evidence_root=tmp_path)
    data["records"][1]["raw_evidence"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="hash mismatch"):
        evaluate_caller_outcomes(data, evidence_root=tmp_path)
    data["records"][1]["raw_evidence"]["ref"] = "../outside.json"
    with pytest.raises(ValueError, match="relative path"):
        evaluate_caller_outcomes(data, evidence_root=tmp_path)


def test_local_receipt_cli_checks_exact_json_types_and_never_promotes(tmp_path, capsys):
    from local_ai_hub.caller_outcome_evaluation import RECEIPT_SCHEMA

    data = bundle()
    for index, row in enumerate(data["records"]):
        receipt = {"schema": RECEIPT_SCHEMA, "record": {key: value for key, value in row.items() if key != "raw_evidence"}}
        raw = json.dumps(receipt).encode()
        (tmp_path / f"run-{index}.json").write_bytes(raw)
        row["raw_evidence"] = {"ref": f"run-{index}.json", "sha256": hashlib.sha256(raw).hexdigest()}
    records = tmp_path / "records.json"
    records.write_text(json.dumps(data), encoding="utf-8")
    assert main(["--records", str(records), "--evidence-root", str(tmp_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["automatic_promotion"] is False
    path = tmp_path / "run-0.json"
    receipt = json.loads(path.read_bytes())
    receipt["record"]["outcome"]["final_correctness"] = 1
    raw = json.dumps(receipt).encode()
    path.write_bytes(raw)
    data["records"][0]["raw_evidence"]["sha256"] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="record mismatch"):
        evaluate_caller_outcomes(data, evidence_root=tmp_path)


def test_measured_paired_deltas_preserve_quality_and_provider_fields():
    data = bundle()
    hub = data["records"][1]
    hub["outcome"].update(wall_time_ms=60, interventions=1)
    hub["cloud_usage"].update(input_tokens=300, output_tokens=70, cost_usd=.007)
    report = evaluate_caller_outcomes(data)
    row = comparison(report)
    assert row["metrics"]["outcome.wall_time_ms"]["candidate_minus_baseline"] == -40
    assert row["metrics"]["cloud_usage.input_tokens"]["candidate_minus_baseline"] == -200
    assert row["metrics"]["cloud_usage.cached_input_tokens"]["candidate_case_mean"] == 200
    assert row["metrics"]["outcome.interventions"]["candidate_minus_baseline"] == 1
    assert row["quality"]["status"] == "observed_non_regression"
    assert row["pairs"][0]["candidate"]["cloud_usage"]["cost_usd"] == .007
    assert report["inference_performed"] is report["qualification_created"] is report["automatic_promotion"] is False
    assert report["timing_is_quality_evidence"] is False
    assert row["metrics"]["outcome.wall_time_ms"]["candidate_p95"] is None
    assert "candidate_measured_total" not in row["metrics"]["local_usage.peak_ram_bytes"]


def test_faster_but_incorrect_run_is_a_quality_regression():
    data = bundle()
    data["records"][1]["outcome"].update(final_correctness=False, coverage=.5, wall_time_ms=1,
                                       downstream_corrections=2, failures=1)
    result = comparison(evaluate_caller_outcomes(data))
    assert result["quality"]["status"] == "observed_regression"
    assert result["quality"]["cases_with_regression"] == ["case-1"]
    assert result["quality"]["automatic_promotion"] is False


def test_missing_provider_fields_and_quality_are_unknown_not_zero():
    data = bundle()
    data["records"][1]["cloud_usage"] = {"source": "unavailable"}
    data["records"][1]["outcome"].pop("final_correctness")
    data["records"][1]["outcome"].pop("coverage")
    result = comparison(evaluate_caller_outcomes(data))
    tokens = result["metrics"]["cloud_usage.input_tokens"]
    assert tokens["paired_observations"] == 0
    assert tokens["missing_candidate"] == 1
    assert tokens["baseline_measured_total"] is tokens["candidate_minus_baseline"] is None
    assert result["quality"]["status"] == "incomplete"
    assert result["quality"]["missing_paired_fields"] == 2


def test_repeated_trials_do_not_inflate_case_weight_or_sample_count():
    rows = []
    for trial in range(10):
        baseline, hub = record(trial=str(trial)), record(trial=str(trial), variant="hub")
        hub["outcome"]["wall_time_ms"] = 10
        rows.extend((baseline, hub))
    baseline, hub = record(case="case-2"), record(case="case-2", variant="hub")
    hub["outcome"]["wall_time_ms"] = 200
    rows.extend((baseline, hub))
    report = evaluate_caller_outcomes(bundle(*rows))
    metric = comparison(report)["metrics"]["outcome.wall_time_ms"]
    assert report["unique_case_count"] == metric["unique_cases"] == 2
    assert metric["paired_observations"] == 11
    assert metric["candidate_case_mean"] == 105
    assert metric["candidate_minus_baseline"] == 5


def test_twenty_repeated_observations_provide_descriptive_p95_not_twenty_cases():
    rows = [row for trial in range(20) for row in (record(trial=str(trial)), record(trial=str(trial), variant="hub"))]
    metric = comparison(evaluate_caller_outcomes(bundle(*rows)))["metrics"]["outcome.wall_time_ms"]
    assert metric["unique_cases"] == 1
    assert metric["candidate_p95"] == 100


@pytest.mark.parametrize("field", SCOPE_HASHES + ("host_id", "cache_state"))
def test_incomparable_scope_is_rejected(field):
    data = bundle()
    data["records"][1]["scope"][field] = "other-host" if field == "host_id" else "warm" if field == "cache_state" else digest("different")
    with pytest.raises(ValueError, match="incomparable|case identity"):
        evaluate_caller_outcomes(data)


@pytest.mark.parametrize("mutation", [
    lambda row: row.update(measurement_kind="simulated"),
    lambda row: row["outcome"].update(wall_time_ms=float("nan")),
    lambda row: row["outcome"].update(coverage=1.01),
    lambda row: row["outcome"].update(interventions=True),
    lambda row: row["outcome"].update(final_correctness=1),
    lambda row: row["cloud_usage"].update(source="estimated"),
    lambda row: row["cloud_usage"].update(cached_input_tokens=501),
    lambda row: row["cloud_usage"].update(source="unavailable"),
    lambda row: row["local_usage"].update(cpu_time_ms=-1),
    lambda row: row["review"].update(method="unreviewed"),
    lambda row: row.update(qualified=True),
])
def test_malformed_or_invented_measurements_are_rejected(mutation):
    data = bundle()
    mutation(data["records"][1])
    with pytest.raises(ValueError):
        evaluate_caller_outcomes(data)


def test_different_calling_model_is_not_a_hub_only_comparison():
    data = bundle()
    data["records"][1]["cloud_usage"]["model"] = "different-caller"
    with pytest.raises(ValueError, match="cloud provider/model"):
        evaluate_caller_outcomes(data)


def test_duplicate_runs_evidence_and_alias_cases_are_rejected():
    data = bundle()
    for field in ("run_id", "raw_evidence"):
        changed = deepcopy(data)
        changed["records"][1][field] = changed["records"][0][field]
        with pytest.raises(ValueError, match="duplicate"):
            evaluate_caller_outcomes(changed)
    changed = deepcopy(data)
    changed["records"][1]["case_id"] = "same-input-under-another-name"
    with pytest.raises(ValueError, match="aliases"):
        evaluate_caller_outcomes(changed)


def test_missing_baseline_or_unequal_alternative_case_sets_rejected():
    with pytest.raises(ValueError, match="agent_only"):
        evaluate_caller_outcomes(bundle(record(variant="hub"), record(variant="other")))
    rows = (record(), record(variant="hub"), record(variant="other"),
            record(case="case-2"), record(case="case-2", variant="hub"))
    with pytest.raises(ValueError, match="same paired observations"):
        evaluate_caller_outcomes(bundle(*rows))


def test_cold_and_warm_protocols_are_separate_groups():
    rows = [record(), record(variant="hub"), record(case="case-2"), record(case="case-2", variant="hub")]
    for row in rows[2:]:
        row["scope"]["cache_state"] = "warm"
    report = evaluate_caller_outcomes(bundle(*rows))
    assert len(report["groups"]) == 2
    assert {group["scope"]["cache_state"] for group in report["groups"]} == {"cold", "warm"}


def manifest_reference(row, manifest):
    route = manifest["tasks"]["classify"]["routes"][0]
    row["local_usage"]["model_calls"] = 1
    row["hub"] = {"capability_generation": manifest["generation_id"], "executions": [{
        **{key: route[key] for key in ("qualification_id", "model_digest", "provider", "device", "runtime_version")},
        "call_count": 1,
    }]}


def resolved_manifest():
    data = evidence()
    return resolve_execution_manifest(config(), installed=data["installed"],
                                      qualifications=data["qualifications"], host_results=data["host_results"])


def test_alternative_comparisons_match_snapshot_and_preference_without_promoting():
    manifest = resolved_manifest()
    rows = (record(preference="quality"), record(variant="local-a", preference="quality"),
            record(variant="local-b", preference="quality"))
    for row in rows[1:]:
        manifest_reference(row, manifest)
    rows[2]["outcome"]["wall_time_ms"] = 40
    report = evaluate_caller_outcomes(bundle(*rows), manifest=manifest)
    group = report["groups"][0]
    assert group["preference"] == "quality"
    assert len(group["qualified_alternative_comparisons"]) == 1
    alternative = group["qualified_alternative_comparisons"][0]
    assert alternative["metrics"]["outcome.wall_time_ms"]["candidate_minus_baseline"] == -60
    assert alternative["quality"]["status"] == "observed_non_regression"
    assert alternative["quality"]["statistical_superiority_established"] is False
    rows[2]["hub"]["executions"][0]["runtime_version"] = "different-runtime"
    mismatch = evaluate_caller_outcomes(bundle(*rows), manifest=manifest)["groups"][0]
    assert not mismatch["qualified_alternative_comparisons"]
    assert mismatch["comparisons_to_agent_only"][1]["qualification_reference_status_counts"] == {"execution_not_in_green_snapshot": 1}


def test_qualification_refs_require_complete_actual_call_counts_and_manifest():
    manifest = resolved_manifest()
    data = bundle()
    manifest_reference(data["records"][1], manifest)
    row = comparison(evaluate_caller_outcomes(data))
    assert row["qualification_reference_status_counts"] == {"manifest_snapshot_not_supplied": 1}
    data["records"][1]["local_usage"]["model_calls"] = 2
    with pytest.raises(ValueError, match="every reported local model call"):
        evaluate_caller_outcomes(data, manifest=manifest)


@pytest.mark.parametrize("content", ['{"schema":1,"schema":2}', '{"x":NaN}', '{"x":Infinity}'])
def test_json_parser_rejects_duplicate_or_nonfinite_data(tmp_path, content):
    path = tmp_path / "records.json"
    path.write_text(content)
    with pytest.raises(ValueError):
        load_bounded_json(path)


def test_json_read_is_bounded(tmp_path):
    path = tmp_path / "records.json"
    path.write_text(" " * 11)
    with pytest.raises(ValueError, match="exceeds"):
        load_bounded_json(path, max_bytes=10)


def test_cli_is_offline_and_preserves_existing_reports(tmp_path, monkeypatch, capsys):
    def no_network(*args, **kwargs):
        raise AssertionError("offline outcome comparison attempted a network connection")
    monkeypatch.setattr(socket, "create_connection", no_network)
    source, target = tmp_path / "records.json", tmp_path / "report.json"
    source.write_text(json.dumps(bundle()))
    assert main(["--records", str(source), "--output", str(target)]) == 0
    report = json.loads(target.read_text())
    assert report["record_count"] == 2 and report["inference_performed"] is False
    original = target.read_bytes()
    with pytest.raises(SystemExit) as exc:
        main(["--records", str(source), "--output", str(target)])
    assert exc.value.code == 1
    assert target.read_bytes() == original
    assert "rejected" in capsys.readouterr().err


def test_rejected_cli_input_does_not_write_a_report(tmp_path):
    source, target = tmp_path / "records.json", tmp_path / "report.json"
    data = bundle()
    data["records"][1]["scope"]["permissions_sha256"] = digest("different-permissions")
    source.write_text(json.dumps(data))
    with pytest.raises(SystemExit):
        main(["--records", str(source), "--output", str(target)])
    assert not target.exists()


@pytest.mark.parametrize("same_pair", [True, False])
@pytest.mark.parametrize("same_digest", [True, False])
def test_reused_raw_evidence_reference_is_not_a_distinct_observation(same_pair, same_digest):
    data = bundle(record(), record(variant="hub"))
    if not same_pair:
        data["records"].extend([record(trial="2"), record(trial="2", variant="hub")])
    # A distinct digest does not make the same exact evidence reference distinct.
    original = data["records"][0]["raw_evidence"]
    repeated = data["records"][-1]["raw_evidence"]
    assert original["sha256"] != repeated["sha256"]
    repeated["ref"] = original["ref"]
    if same_digest:
        repeated["sha256"] = original["sha256"]
    with pytest.raises(ValueError, match="duplicate run or raw evidence reference"):
        evaluate_caller_outcomes(data)


def test_distinct_raw_evidence_references_preserve_repeated_observations():
    data = bundle(record(), record(variant="hub"), record(trial="2"), record(trial="2", variant="hub"))
    report = evaluate_caller_outcomes(data)
    assert report["paired_observation_count"] == 2
    assert report["unique_case_count"] == 1
    assert report["evidence_verification"] == "references_not_replayed_or_authenticated"
    assert report["automatic_promotion"] is False
