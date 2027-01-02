from copy import deepcopy

import pytest


def test_draft_requires_independent_identity():
    args = fixture()
    args["draft_identity"]["draft_sha256"] = "9" * 64
    with pytest.raises(ValueError, match="draft identity"):
        qualify_preprocessing_candidate(**args)
    args = fixture()
    args.pop("draft_identity")
    with pytest.raises(ValueError, match="draft identity"):
        qualify_preprocessing_candidate(**args)


def test_draft_rejects_different_fact_workload_and_evidence_class():
    args = fixture()
    report = args["draft_report"]
    report["rows"][0]["with_draft"]["score"]["required_fact_total"] = 2
    from tools.model_training.reviewed_qwen_speculation import _phase_measurements, derive_dflash_receipt

    report["by_phase"] = _phase_measurements(report["rows"])
    args["draft_receipt"] = derive_dflash_receipt(
        report, candidate_identity=args["identities"]["candidate"],
        metadata={"pipeline_manifest_sha256": args["pipeline_sha256"], "holdout_identity_sha256": "f" * 64,
                  "speculation_dataset_sha256": "1" * 64, "output_schema_sha256": args["schema_sha256"]},
        case_ids=[row["case_id"] for row in report["rows"]])
    args["draft_receipt_sha256"] = _digest(args["draft_receipt"])
    with pytest.raises(ValueError, match="fact workload"):
        qualify_preprocessing_candidate(**args)

    args = fixture()
    args["draft_report"]["evidence_class"] = "operator-reviewed-local"
    with pytest.raises(ValueError, match="evidence class"):
        qualify_preprocessing_candidate(**args)


def test_draft_speed_uses_end_to_end_latency():
    args = fixture()
    report = args["draft_report"]
    for row in report["rows"]:
        row["with_draft"]["elapsed_ms"] = 100
    from tools.model_training.reviewed_qwen_speculation import _phase_measurements, derive_dflash_receipt

    report["by_phase"] = _phase_measurements(report["rows"])
    args["draft_receipt"] = derive_dflash_receipt(
        report, candidate_identity=args["identities"]["candidate"],
        metadata={"pipeline_manifest_sha256": args["pipeline_sha256"], "holdout_identity_sha256": "f" * 64,
                  "speculation_dataset_sha256": "1" * 64, "output_schema_sha256": args["schema_sha256"]},
        case_ids=[row["case_id"] for row in report["rows"]])
    args["draft_receipt_sha256"] = _digest(args["draft_receipt"])
    result = qualify_preprocessing_candidate(**args)
    assert result["checks"]["draft_speedup"] is False
    assert result["draft"]["speedup"] == pytest.approx(.1)


from local_ai_hub.preprocessing_paired_benchmark import _digest, run_paired_preprocessing
from tools.model_training.qualify_preprocessing_candidate import qualify_preprocessing_candidate


def fixture(target="qwen35_4b_q4_dflash2", evidence_class="synthetic-fixture"):
    identities = {arm: {key: digit * 64 for key in
                  ("artifact_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256")}
                  for arm, digit in (("baseline", "a"), ("candidate", "b"))}
    identities["candidate"]["hardware_sha256"] = identities["baseline"]["hardware_sha256"]
    reports = []
    for phase in ("cold", "warm"):
        cases = [{"id": f"{language}-{sample}", "language": language, "phase": phase, "source": "Alpha source",
                  "messages": [{"role": "user", "content": "Alpha source"}], "expected": {"name": "Alpha"},
                  "evidence": [{"field": "name", "start": 0, "end": 5, "quote": "Alpha"}]}
                 for language in ("cs", "en") for sample in ("cold", "warm")]

        def execute(prompt, arm):
            return {"identity": identities[arm], "input_sha256": _digest(prompt), "text": '{"name":"Alpha"}',
                    "complete": True, "elapsed_ms": 10, "ttft_ms": 3, "prefill_ms": 2,
                    "output_tokens": 2, "ram_bytes": 100, "vram_bytes": 50}

        result = run_paired_preprocessing(cases=cases, output_schema={"type": "object"},
            identities=identities, admitted=lambda *_: True, execute=execute, evidence_class=evidence_class)
        reports.append({**result, "holdout_identity_sha256": "f" * 64,
                        "speculation_dataset_sha256": "1" * 64,
                        "pipeline_manifest_sha256": "c" * 64, "contract_version": "card-v1",
                        "split_counts": {"train": 2, "dev": 2, "test": 4}})
    draft = {"schema": "dflash2-measurement-v1", "draft_family": "DFlash2",
             "candidate_identity": identities["candidate"], "pipeline_sha256": "c" * 64,
             "case_ids_sha256": _digest(["cs-cold", "cs-warm", "en-cold", "en-warm"]), "draft_sha256": "d" * 64,
             "proposed_tokens": 100, "accepted_tokens": 60, "no_draft_tokens_per_second": 10,
             "draft_tokens_per_second": 12, "peak_vram_bytes": 50, "evidence_class": evidence_class}
    limits = {"min_exact_rate": .8, "min_schema_rate": .9, "min_completion_rate": .9,
              "min_fact_recall": .8, "max_exact_regression": 0, "max_fact_regression": 0,
              "max_p95_ms": 20, "max_ram_bytes": 200, "max_vram_bytes": 100,
              "min_cases_per_language_phase": 1, "min_long_source_bytes": 10,
              "min_long_cases_per_language_phase": 1, "min_draft_acceptance": .5, "min_draft_speedup": 1.1,
              "max_p95_ttft_ms": 5, "max_p95_prefill_ms": 4, "min_e2e_tokens_per_second": 150}
    qwen = target == "qwen35_4b_q4_dflash2"
    export = {"schema": "qwen_preprocessing_q4_export.v1" if qwen else "gemma_qat_q4_export.v1",
              "status": "exported_unqualified", "data_class": evidence_class,
              "gguf_sha256": identities["candidate"]["artifact_sha256"],
              "tensor_inspection": {"target": "Q4_K_M" if qwen else "Q4_0", "decoder_types": {"12" if qwen else "2": 1}},
              "training_receipt_sha256": "e" * 64, "qualified": False, "activated": False}
    args = {"export_manifest": export, "export_manifest_sha256": _digest(export),
            "reports": reports, "report_sha256": [_digest(report) for report in reports],
            "identities": identities, "pipeline_sha256": "c" * 64, "contract_version": "card-v1",
            "schema_sha256": _digest({"type": "object"}), "target": target, "limits": limits}
    if target == "qwen35_4b_q4_dflash2":
        from tools.model_training.reviewed_qwen_speculation import derive_dflash_receipt, _phase_measurements

        candidate = identities["candidate"]
        native_identity = {"target_sha256": candidate["artifact_sha256"], "draft_sha256": "d" * 64,
                           **{key: candidate[key] for key in ("runtime_sha256", "hardware_sha256", "generation_sha256")}}
        native_report = {"schema": "qwen_speculative_paired_measurement.v1", "identity": native_identity,
                         "dataset_sha256": "1" * 64, "output_schema_sha256": _digest({"type": "object"}),
                         "evidence_class": evidence_class, "qualified": False, "activated": False,
                         "rows": [{"case_id": f"{language}-{phase}", "language": language, "phase": phase,
                                   "target_only": {"draft_n": 0, "accepted_n": 0, "predicted_n": 10,
                                                   "predicted_ms": 1000, "peak_vram_bytes": 50},
                                   "with_draft": {"draft_n": 50, "accepted_n": 30, "predicted_n": 12,
                                                  "predicted_ms": 1000, "peak_vram_bytes": 50}}
                                  for language in ("cs", "en") for phase in ("cold", "warm")]}
        for row in native_report["rows"]:
            for mode in ("target_only", "with_draft"):
                row[mode].update(elapsed_ms=8 if mode == "with_draft" else 10, ttft_ms=None, peak_ram_bytes=100)
                row[mode]["finish_reason"] = "stop"
                row[mode]["score"] = {"schema_pass": True, "exact_match": True,
                                      "required_fact_total": 1, "required_fact_hits": 1}
        native_report["phase_preparation"] = {"source": "runtime-owner", "requests": [
            {"case_id": row["case_id"], "mode": mode, "phase": row["phase"]}
            for row in native_report["rows"] for mode in ("target_only", "with_draft")]}
        native_report["by_phase"] = _phase_measurements(native_report["rows"])
        draft = derive_dflash_receipt(native_report, candidate_identity=candidate,
            metadata={"pipeline_manifest_sha256": "c" * 64, "holdout_identity_sha256": "f" * 64,
                      "speculation_dataset_sha256": "1" * 64, "output_schema_sha256": _digest({"type": "object"})},
            case_ids=["cs-cold", "cs-warm", "en-cold", "en-warm"])
        args.update(draft_receipt=draft, draft_receipt_sha256=_digest(draft), draft_report=native_report,
                    draft_identity=native_identity)
    return args


def test_long_context_checks_use_verified_utf8_sources():
    from tools.model_training.qualify_preprocessing_candidate import _long_context_checks

    cases = [{"id": language, "source": "ěěě"} for language in ("cs", "en")]
    rows = {(language, phase): {"language": language, "complete": True, "schema_pass": True,
                                "exact_match": True, "required_fact_hits": 1, "required_fact_count": 1,
                                "elapsed_ms": 10, "ttft_ms": 3, "prefill_ms": 2, "output_tokens": 2,
                                "ram_bytes": 100, "vram_bytes": 50}
            for language in ("cs", "en") for phase in ("cold", "warm")}
    limits = {"min_long_source_bytes": 6, "min_long_cases_per_language_phase": 1,
              "min_exact_rate": 1, "min_fact_recall": 1, "min_schema_rate": 1, "min_completion_rate": 1,
              "max_exact_regression": 0, "max_fact_regression": 0,
              "max_p95_ms": 20, "max_ram_bytes": 200, "max_vram_bytes": 100,
              "max_p95_ttft_ms": 5, "max_p95_prefill_ms": 4, "min_e2e_tokens_per_second": 150}
    arms = {"baseline": deepcopy(rows), "candidate": deepcopy(rows)}
    checks, metrics = _long_context_checks(cases, arms, limits)
    assert all(checks.values())
    assert metrics["long/cs/warm"]["candidate"]["p95_ms"] == 10
    arms["candidate"][("cs", "warm")]["exact_match"] = False
    arms["candidate"][("cs", "warm")]["elapsed_ms"] = 30
    arms["candidate"][("cs", "warm")]["complete"] = False
    arms["candidate"][("cs", "warm")]["schema_pass"] = False
    checks, _ = _long_context_checks(cases, arms, limits)
    assert not checks["long/cs/warm/quality"]
    assert not checks["long/cs/warm/resources"]
    assert not checks["long/cs/warm/schema"]
    assert not checks["long/cs/warm/completion"]
    limits["min_long_source_bytes"] = 7
    assert not _long_context_checks(cases, arms, limits)[0]["long/en/cold/coverage"]
    with pytest.raises(ValueError, match="long-context limits"):
        _long_context_checks(cases, arms, {})


def test_synthetic_never_promotes_and_reviewed_evidence_is_shadow_only(monkeypatch):
    synthetic = qualify_preprocessing_candidate(**fixture())
    assert synthetic["recommendation"] == "retain_baseline"
    mixed = fixture(evidence_class="operator-reviewed-local")
    mixed["export_manifest"]["data_class"] = "synthetic-fixture"
    mixed["export_manifest_sha256"] = _digest(mixed["export_manifest"])
    assert qualify_preprocessing_candidate(**mixed)["recommendation"] == "retain_baseline"
    # Reports alone cannot prove membership in the approved holdout.
    unbound = qualify_preprocessing_candidate(**fixture(evidence_class="operator-reviewed-local"))
    assert unbound["recommendation"] == "retain_baseline"
    assert unbound["holdout_content_verified"] is False
    # Exercise policy separately from the adapter's content validation.
    monkeypatch.setattr("tools.model_training.preprocessing_holdout_adapter.verify_preprocessing_holdout_reports",
                        lambda **kwargs: None)
    monkeypatch.setattr("tools.model_training.preprocessing_holdout_adapter.prepare_reviewed_preprocessing_holdout",
                        lambda **kwargs: ([{"id": f"{language}-{sample}", "source": "Alpha source"}
                                           for language in ("cs", "en") for sample in ("cold", "warm")], {}))
    holdout = {"manifest": {}, "annotations": {}, "output_schema": {}}
    reviewed = qualify_preprocessing_candidate(**fixture(evidence_class="operator-reviewed-local"), holdout=holdout)
    assert reviewed["recommendation"] == "shadow_candidate"
    assert reviewed["activation_eligible"] is False
    assert reviewed["draft"]["acceptance"] == .6
    gemma = qualify_preprocessing_candidate(**fixture("gemma4_e2b_qat_q4", "operator-reviewed-local"), holdout=holdout)
    assert gemma["draft"] is None and gemma["recommendation"] == "shadow_candidate"


def test_gate_rebuilds_full_bilingual_holdout_before_recommendation():
    from test_pipeline_export import _example, _seal
    from file_card_fixture import CONTRACT, file_card_prompt_text
    from local_ai_hub.preprocess import FILE_CARD_GENERATION_SCHEMA
    from tools.model_training.preprocessing_holdout_adapter import run_reviewed_file_card_holdout

    examples = [_example("train", "train", "Training source Alpha."),
                _example("dev", "dev", "Development source Beta."),
                _example("cs", "test", "Český zdroj Gamma."),
                _example("en", "test", "English source Delta.")]
    for row in examples:
        row["sample"]["provenance"]["source"] = "synthetic-fixture"
    manifest = _seal({"task_type": "preprocessing", "examples": examples})
    schema = FILE_CARD_GENERATION_SCHEMA
    annotations = {}
    for row in examples[2:]:
        source = row["sample"]["input"]["source"]
        annotations[row["record_id"]] = {"language": row["record_id"], "phase": "warm",
            "evidence": [{"field": "purpose", "start": 0, "end": len(source), "quote": source}]}
    args = fixture("gemma4_e2b_qat_q4")
    identities = args["identities"]

    def execute(prompt, arm):
        return {"identity": identities[arm], "input_sha256": _digest(prompt), "text": file_card_prompt_text(prompt),
                "complete": True, "elapsed_ms": 10, "output_tokens": 2, "ram_bytes": 100, "vram_bytes": 0}

    reports = []
    for phase in ("cold", "warm"):
        for annotation in annotations.values():
            annotation["phase"] = phase
        reports.append(run_reviewed_file_card_holdout(manifest=manifest, annotations=annotations,
            contract=CONTRACT, identities=identities, admitted=lambda *_: True, execute=execute,
            evidence_class="synthetic-fixture"))
    args.update(reports=reports, report_sha256=[_digest(report) for report in reports],
                pipeline_sha256=manifest["sha256"], contract_version=CONTRACT,
                schema_sha256=_digest(schema),
                holdout={"manifest": manifest, "annotations": annotations, "output_schema": schema})
    args["limits"].update(min_grounding_rate=.9, min_reference_claim_precision=.8,
                          min_reference_claim_recall=.8)
    result = qualify_preprocessing_candidate(**args)
    assert result["holdout_content_verified"] is True
    assert result["recommendation"] == "retain_baseline"
    for arm in ("baseline", "candidate"):
        reports[0]["cases"][arm][0]["input_sha256"] = "0" * 64
    args["report_sha256"][0] = _digest(reports[0])
    with pytest.raises(ValueError, match="case input mismatch"):
        qualify_preprocessing_candidate(**args)


def test_export_must_identify_the_measured_quantized_weights():
    args = fixture()
    args["export_manifest"]["gguf_sha256"] = "f" * 64
    args["export_manifest_sha256"] = _digest(args["export_manifest"])
    with pytest.raises(ValueError, match="quantized candidate"):
        qualify_preprocessing_candidate(**args)


def test_changed_weights_and_incomplete_phases_fail_closed():
    args = fixture()
    draft = deepcopy(args["draft_receipt"])
    draft["candidate_identity"]["artifact_sha256"] = "e" * 64
    args.update(draft_receipt=draft, draft_receipt_sha256=_digest(draft))
    with pytest.raises(ValueError, match="exact candidate"):
        qualify_preprocessing_candidate(**args)
    args = fixture()
    args["reports"].pop()
    args["report_sha256"].pop()
    with pytest.raises(ValueError, match="cold and warm"):
        qualify_preprocessing_candidate(**args)
    args = fixture()
    args["reports"][0]["holdout_identity_sha256"] = "e" * 64
    args["report_sha256"][0] = _digest(args["reports"][0])
    with pytest.raises(ValueError, match="same holdout"):
        qualify_preprocessing_candidate(**args)
    args = fixture()
    args["reports"][0]["cases"]["candidate"][0]["complete"] = False
    with pytest.raises(ValueError, match="digest mismatch"):
        qualify_preprocessing_candidate(**args)


def test_draft_speed_and_memory_regression_blocks_shadow():
    args = fixture(evidence_class="operator-reviewed-local")
    from tools.model_training.reviewed_qwen_speculation import derive_dflash_receipt

    from tools.model_training.reviewed_qwen_speculation import _phase_measurements
    for row in args["draft_report"]["rows"]:
        row["with_draft"]["predicted_n"] = 5
        row["with_draft"]["elapsed_ms"] = 100
        row["with_draft"]["peak_vram_bytes"] = 101
    args["draft_report"]["by_phase"] = _phase_measurements(args["draft_report"]["rows"])
    args["draft_receipt"] = derive_dflash_receipt(args["draft_report"],
        candidate_identity=args["identities"]["candidate"],
        metadata={"pipeline_manifest_sha256": args["pipeline_sha256"], "holdout_identity_sha256": "f" * 64,
                  "speculation_dataset_sha256": "1" * 64, "output_schema_sha256": args["schema_sha256"]},
        case_ids=["cs-cold", "cs-warm", "en-cold", "en-warm"])
    args["draft_receipt_sha256"] = _digest(args["draft_receipt"])
    result = qualify_preprocessing_candidate(**args)
    assert not result["checks"]["draft_speedup"]
    assert not result["checks"]["draft_vram"]
    assert result["recommendation"] == "retain_baseline"


def test_runtime_timing_coverage_and_throughput_gate():
    args = fixture()
    result = qualify_preprocessing_candidate(**args)
    assert result["metrics"]["candidate"]["e2e_tokens_per_second"] == 200
    assert result["metrics"]["candidate"]["p95_ttft_ms"] == 3
    args["reports"][0]["cases"]["baseline"][0]["ttft_ms"] = None
    args["report_sha256"][0] = _digest(args["reports"][0])
    args["limits"]["min_e2e_tokens_per_second"] = 201
    result = qualify_preprocessing_candidate(**args)
    assert result["checks"]["p95_ttft_ms"] is False
    assert result["checks"]["e2e_throughput"] is False
    assert result["recommendation"] == "retain_baseline"


def test_invalid_or_missing_reviewed_timing_is_rejected():
    args = fixture(evidence_class="operator-reviewed-local")
    del args["limits"]["max_p95_prefill_ms"]
    with pytest.raises(ValueError, match="max_p95_prefill_ms"):
        qualify_preprocessing_candidate(**args)
    args = fixture()
    args["reports"][0]["cases"]["candidate"][0]["prefill_ms"] = 11
    args["report_sha256"][0] = _digest(args["reports"][0])
    with pytest.raises(ValueError, match="timing"):
        qualify_preprocessing_candidate(**args)


def test_quality_regression_blocks_shadow():
    args = fixture(evidence_class="operator-reviewed-local")
    args["reports"][0]["cases"]["candidate"][0]["exact_match"] = False
    args["report_sha256"][0] = _digest(args["reports"][0])
    result = qualify_preprocessing_candidate(**args)
    assert result["checks"]["cs/cold/exact"] is False
    assert result["recommendation"] == "retain_baseline"


def test_qualification_cli_rejects_ambiguous_json(tmp_path):
    import json
    import subprocess
    import sys

    request = tmp_path / "request.json"
    request.write_text(json.dumps(fixture()), encoding="utf-8")
    command = [sys.executable, "-m", "tools.model_training.qualify_preprocessing_candidate", str(request)]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["recommendation"] == "retain_baseline"
    for invalid in ('{"target":"a","target":"b"}', '{"value":NaN}'):
        request.write_text(invalid, encoding="utf-8")
        result = subprocess.run(command, capture_output=True, text=True)
        assert result.returncode == 2 and "qualification failed" in result.stderr
