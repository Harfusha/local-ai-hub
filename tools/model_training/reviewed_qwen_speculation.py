"""Measure DFlash2 on the exact approved preprocessing holdout."""
from __future__ import annotations

from copy import deepcopy
import math
import re

from local_ai_hub.owned_qwen_speculation_measurement import measure_owned_qwen_speculation
from local_ai_hub.preprocessing_paired_benchmark import _digest
from .preprocessing_holdout_adapter import prepare_reviewed_preprocessing_holdout, speculation_judgments
from .export_nomic_q5 import MODEL_STORE
from .verify_preprocessing_export import verify_preprocessing_export
from .qualify_qwen_speculation import run_paired_speculation


def run_reviewed_qwen_speculation(*, manifest, annotations, output_schema, candidate_identity,
                                  draft_identity, admitted, execute, evidence_class="unverified"):
    """Run through the resource owner and derive a gate receipt from native counters.

    The owner must execute both modes under its own live resource admission.
    No model is started here. Missing memory measurements prevent a receipt.
    """
    cases, metadata = prepare_reviewed_preprocessing_holdout(
        manifest=manifest, annotations=annotations, output_schema=output_schema, evidence_class=evidence_class)
    if (type(candidate_identity) is not dict or set(candidate_identity) != {
            "artifact_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256"}):
        raise ValueError("exact candidate identity required")
    if (type(draft_identity) is not dict or set(draft_identity) != {
            "target_sha256", "draft_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256"}
            or draft_identity["target_sha256"] != candidate_identity["artifact_sha256"]
            or any(draft_identity[key] != candidate_identity[key]
                   for key in ("runtime_sha256", "hardware_sha256", "generation_sha256"))):
        raise ValueError("draft runtime must match the measured candidate")
    if any(case["phase"] not in ("cold", "warm") or case["language"] not in ("cs", "en", "other")
           for case in cases):
        raise ValueError("invalid holdout annotations")
    judgments = speculation_judgments(cases)
    report = run_paired_speculation(cases=judgments, output_schema=output_schema, identity=draft_identity,
                                    admitted=admitted, execute=execute, evidence_class=evidence_class)
    receipt = derive_dflash_receipt(report, candidate_identity=candidate_identity, metadata=metadata,
                                    case_ids=[case["id"] for case in cases])
    return {"report": report, "receipt": receipt, "receipt_sha256": _digest(receipt)}


def run_owned_reviewed_qwen_speculation(*, owner, export_directory, export_manifest_sha256,
                                        training_receipt_sha256, model_store=MODEL_STORE, **kwargs):
    """Run through a resource owner that admits and identifies each native mode.

    owner.admit(identity, mode) and owner.current(identity, mode) must verify
    the exact live model, runtime, configuration and resource lease. The
    endpoint returns port, model_alias, seed, max_tokens, timeout_seconds and
    sample_memory. owner.prepare_phase(identity, mode, phase, case_id) must
    confirm the requested cold/warm state immediately before each request.
    The owner controls any permitted preparation. owner.close() must confirm
    cleanup before releasing capacity.
    """
    kwargs = deepcopy(kwargs)
    identity = kwargs["draft_identity"]
    prepared = []

    def admitted(identity, mode):
        return owner.admit(deepcopy(identity), mode) is True and owner.current(deepcopy(identity), mode) is True

    def execute(prompt, mode):
        current = lambda: owner.current(deepcopy(identity), mode) is True
        if not current():
            raise RuntimeError("qwen_speculation_owner_lost")
        phase = kwargs["annotations"][prompt["id"]]["phase"]
        prepare = getattr(owner, "prepare_phase", None)
        if not callable(prepare) or prepare(deepcopy(identity), mode, phase, prompt["id"]) is not True:
            raise RuntimeError("qwen_speculation_phase_unconfirmed")
        endpoint = owner.endpoint(deepcopy(identity), mode)
        if type(endpoint) is not dict or set(endpoint) != {
                "port", "model_alias", "seed", "max_tokens", "timeout_seconds", "sample_memory"}:
            raise ValueError("invalid owned Qwen endpoint")
        result = measure_owned_qwen_speculation(**endpoint, identity=identity, mode=mode,
                                                prompt=prompt, current=current)
        prepared.append({"case_id": prompt["id"], "mode": mode, "phase": phase})
        return result

    try:
        manifest = verify_preprocessing_export(directory=export_directory, target="qwen35_4b_q4_dflash2",
            manifest_sha256=export_manifest_sha256, training_receipt_sha256=training_receipt_sha256,
            model_store=model_store)
        if manifest["gguf_sha256"] != kwargs["candidate_identity"]["artifact_sha256"]:
            raise ValueError("verified export differs from candidate")
        if manifest["data_class"] == "synthetic-fixture" and kwargs.get("evidence_class") == "operator-reviewed-local":
            raise ValueError("synthetic export cannot be operator-reviewed")
        result = run_reviewed_qwen_speculation(**kwargs, admitted=admitted, execute=execute)
        report = result["report"]
        phases = {item["case_id"]: item["phase"] for item in prepared}
        if len(prepared) != 2 * len(report["rows"]):
            raise ValueError("incomplete Qwen phase evidence")
        for row in report["rows"]:
            row["phase"] = phases[row["case_id"]]
        report["phase_preparation"] = {"source": "runtime-owner", "requests": prepared}
        report["by_phase"] = _phase_measurements(report["rows"])
        result["receipt"]["speculation_report_sha256"] = _digest(report)
        result["receipt_sha256"] = _digest(result["receipt"])
        return result
    finally:
        if owner.close() is not True:
            raise RuntimeError("qwen_speculation_cleanup_unconfirmed")


def validate_phase_evidence(report):
    """Require owner-prepared phase evidence for production qualification."""
    evidence = report.get("phase_preparation")
    if evidence is None and report.get("evidence_class") != "operator-reviewed-local":
        return
    rows = report.get("rows")
    if (not isinstance(evidence, dict) or evidence.get("source") != "runtime-owner"
            or not isinstance(evidence.get("requests"), list) or not isinstance(rows, list) or not rows):
        raise ValueError("runtime phase evidence required")
    expected = []
    coverage = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("phase") not in ("cold", "warm"):
            raise ValueError("invalid measured phase")
        coverage.add((row.get("language"), row["phase"]))
        expected.extend({"case_id": row["case_id"], "mode": mode, "phase": row["phase"]}
                        for mode in ("target_only", "with_draft"))
    if evidence["requests"] != expected or report.get("by_phase") != _phase_measurements(rows):
        raise ValueError("runtime phase evidence mismatch")
    if report.get("evidence_class") == "operator-reviewed-local" and not {
            (language, phase) for language in ("cs", "en") for phase in ("cold", "warm")} <= coverage:
        raise ValueError("cold/warm Czech and English draft measurements required")


def _phase_measurements(rows):
    """Summarize measured request latency and throughput by prepared phase."""
    def percentile(values, fraction):
        ordered = sorted(values)
        return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)]

    result = {}
    for phase in sorted({row["phase"] for row in rows}):
        selected = [row for row in rows if row["phase"] == phase]
        arms = {}
        for mode in ("target_only", "with_draft"):
            values = [row[mode] for row in selected]
            elapsed = [value["elapsed_ms"] for value in values]
            ttft = [value["ttft_ms"] for value in values if value["ttft_ms"] is not None]
            arms[mode] = {
                "cases": len(values), "elapsed_p50_ms": percentile(elapsed, .5),
                "elapsed_p95_ms": percentile(elapsed, .95),
                "ttft_p95_ms": percentile(ttft, .95) if len(ttft) == len(values) else None,
                "tokens_per_second": 1000 * sum(v["predicted_n"] for v in values)
                                     / sum(v["predicted_ms"] for v in values),
                "peak_ram_bytes": (max(v["peak_ram_bytes"] for v in values)
                                   if all(v["peak_ram_bytes"] is not None for v in values) else None),
                "peak_vram_bytes": (max(v["peak_vram_bytes"] for v in values)
                                    if all(v["peak_vram_bytes"] is not None for v in values) else None),
            }
        result[phase] = arms
    return result


def derive_dflash_receipt(report, *, candidate_identity, metadata, case_ids):
    """Recompute counters from the paired report. Reject incomplete measurements."""
    identity = report.get("identity", {})
    identity_keys = {"target_sha256", "draft_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256"}
    if (not isinstance(identity, dict) or set(identity) != identity_keys
            or any(type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value)
                   for value in identity.values())):
        raise ValueError("invalid native speculation identity")
    if (report.get("schema") != "qwen_speculative_paired_measurement.v1"
            or report.get("qualified") is not False or report.get("activated") is not False
            or report.get("dataset_sha256") != metadata["speculation_dataset_sha256"]
            or report.get("output_schema_sha256") != metadata["output_schema_sha256"]
            or report.get("evidence_class") not in ("unverified", "synthetic-fixture", "operator-reviewed-local")
            or identity.get("target_sha256") != candidate_identity["artifact_sha256"]
            or any(identity.get(key) != candidate_identity[key]
                   for key in ("runtime_sha256", "hardware_sha256", "generation_sha256"))):
        raise ValueError("speculation report identity mismatch")
    rows = report.get("rows")
    if (type(rows) is not list or not rows or len(set(case_ids)) != len(case_ids)
            or any(type(row) is not dict for row in rows)
            or sorted(row.get("case_id", "") for row in rows) != sorted(case_ids)):
        raise ValueError("speculation case coverage mismatch")
    for row in rows:
        for mode in ("target_only", "with_draft"):
            values = row.get(mode)
            if not isinstance(values, dict):
                raise ValueError("missing native speculation arm")
            for key in ("draft_n", "accepted_n", "predicted_n"):
                if type(values.get(key)) is not int or values[key] < 0:
                    raise ValueError("measured draft counters are required")
            memory = values.get("peak_vram_bytes")
            if type(memory) not in (int, float) or not math.isfinite(memory) or memory < 0 or int(memory) != memory:
                raise ValueError("measured draft VRAM is required")
            ms = values.get("predicted_ms")
            if type(ms) not in (int, float) or not math.isfinite(ms) or ms <= 0 or values["predicted_n"] <= 0:
                raise ValueError("invalid measured throughput")
            if (values["accepted_n"] > values["draft_n"]
                    or (mode == "target_only" and values["draft_n"] != 0)
                    or (mode == "with_draft" and values["draft_n"] == 0)):
                raise ValueError("invalid measured draft counters")
            score = values.get("score")
            if (not isinstance(score, dict) or type(score.get("schema_pass")) is not bool
                    or type(score.get("exact_match")) is not bool
                    or type(score.get("required_fact_total")) is not int or score["required_fact_total"] < 1
                    or type(score.get("required_fact_hits")) is not int
                    or not 0 <= score["required_fact_hits"] <= score["required_fact_total"]
                    or values.get("finish_reason") not in ("stop", "length")
                    or row.get("language") not in ("cs", "en", "other")):
                raise ValueError("invalid measured draft quality")

    def quality(selected, mode):
        values = [row[mode] for row in selected]
        total = sum(v["score"]["required_fact_total"] for v in values)
        return {"schema_rate": sum(v["score"]["schema_pass"] for v in values) / len(values),
                "completion_rate": sum(v["finish_reason"] == "stop" for v in values) / len(values),
                "exact_rate": sum(v["finish_reason"] == "stop" and v["score"]["schema_pass"]
                                  and v["score"]["exact_match"] for v in values) / len(values),
                "fact_recall": sum(v["score"]["required_fact_hits"] for v in values
                                   if v["finish_reason"] == "stop" and v["score"]["schema_pass"]) / total}

    def quality_pair(selected):
        return {mode: quality(selected, mode) for mode in ("target_only", "with_draft")}

    def speed(mode):
        return (1000 * sum(row[mode]["predicted_n"] for row in rows)
                / sum(row[mode]["predicted_ms"] for row in rows))

    return {"schema": "dflash2-measurement-v1", "draft_family": "DFlash2",
            "candidate_identity": candidate_identity, "pipeline_sha256": metadata["pipeline_manifest_sha256"],
            "holdout_identity_sha256": metadata["holdout_identity_sha256"],
            "speculation_report_sha256": _digest(report), "case_ids_sha256": _digest(sorted(case_ids)),
            "draft_sha256": identity["draft_sha256"],
            "proposed_tokens": sum(row["with_draft"]["draft_n"] for row in rows),
            "accepted_tokens": sum(row["with_draft"]["accepted_n"] for row in rows),
            "no_draft_tokens_per_second": speed("target_only"), "draft_tokens_per_second": speed("with_draft"),
            "peak_vram_bytes": max(row["with_draft"]["peak_vram_bytes"] for row in rows),
            "quality": quality_pair(rows),
            "quality_by_language": {language: quality_pair([row for row in rows if row["language"] == language])
                                    for language in sorted({row["language"] for row in rows})},
            "evidence_class": report["evidence_class"]}
