"""Check paired preprocessing evidence without activating a model."""
from __future__ import annotations

import hashlib
import json
import math
import re

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_IDENTITY = {"artifact_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256"}


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _number(value, name, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f"invalid {name}")
    return value


def _timing_metrics(rows):
    """Report only complete measurements; elapsed throughput includes all overhead."""
    elapsed = sum(row["elapsed_ms"] for row in rows)
    result = {"e2e_tokens_per_second": 1000 * sum(row["output_tokens"] for row in rows) / elapsed}
    for key in ("ttft_ms", "prefill_ms"):
        values = [row[key] for row in rows if row.get(key) is not None]
        result[key + "_measured"] = len(values)
        result["p95_" + key] = (sorted(values)[math.ceil(.95 * len(values)) - 1]
                               if len(values) == len(rows) else None)
    return result


def _long_context_checks(cases, arms, limits):
    """Check long source texts using verified holdout UTF-8 bytes, not report claims."""
    threshold = limits.get("min_long_source_bytes")
    minimum = limits.get("min_long_cases_per_language_phase")
    if type(threshold) is not int or threshold < 1 or type(minimum) is not int or minimum < 1:
        raise ValueError("explicit long-context limits required")
    sources = {}
    for case in cases:
        rid, source = case["id"], case["source"]
        if rid in sources or not isinstance(source, str):
            raise ValueError("invalid verified source")
        sources[rid] = len(source.encode("utf-8"))
    if set(sources) != {rid for rid, _ in arms["candidate"]}:
        raise ValueError("long-context source coverage mismatch")
    checks, metrics = {}, {}
    for language in ("cs", "en"):
        for phase in ("cold", "warm"):
            keys = [key for key, row in arms["candidate"].items()
                    if row["language"] == language and key[1] == phase and sources[key[0]] >= threshold]
            prefix = f"long/{language}/{phase}"
            checks[prefix + "/coverage"] = len(keys) >= minimum
            if not keys:
                checks[prefix + "/quality"] = False
                continue
            def quality(arm):
                rows = [arms[arm][key] for key in keys]
                return (sum(r["complete"] and r["schema_pass"] and r["exact_match"] for r in rows) / len(rows),
                        sum(r["required_fact_hits"] for r in rows if r["complete"] and r["schema_pass"]) /
                        sum(r["required_fact_count"] for r in rows))
            metrics[prefix] = {}
            for arm in ("baseline", "candidate"):
                rows = [arms[arm][key] for key in keys]
                metrics[prefix][arm] = {
                    "cases": len(rows),
                    "schema_rate": sum(r["schema_pass"] for r in rows) / len(rows),
                    "completion_rate": sum(r["complete"] for r in rows) / len(rows),
                    "p95_ms": sorted(r["elapsed_ms"] for r in rows)[math.ceil(.95 * len(rows)) - 1],
                    "peak_ram_bytes": max(r["ram_bytes"] for r in rows),
                    "peak_vram_bytes": max(r["vram_bytes"] for r in rows),
                    **_timing_metrics(rows),
                }
            measured = metrics[prefix]["candidate"]
            checks[prefix + "/schema"] = measured["schema_rate"] >= limits["min_schema_rate"]
            checks[prefix + "/completion"] = measured["completion_rate"] >= limits["min_completion_rate"]
            checks[prefix + "/resources"] = (measured["p95_ms"] <= limits["max_p95_ms"]
                and measured["peak_ram_bytes"] <= limits["max_ram_bytes"]
                and measured["peak_vram_bytes"] <= limits["max_vram_bytes"])
            for metric in ("p95_ttft_ms", "p95_prefill_ms"):
                checks[prefix + "/" + metric] = (measured[metric] is not None
                    and measured[metric] <= limits["max_" + metric])
            checks[prefix + "/throughput"] = (measured["e2e_tokens_per_second"]
                >= limits["min_e2e_tokens_per_second"])
            baseline, candidate = quality("baseline"), quality("candidate")
            checks[prefix + "/quality"] = (candidate[0] >= limits["min_exact_rate"]
                and candidate[1] >= limits["min_fact_recall"]
                and baseline[0] - candidate[0] <= limits["max_exact_regression"]
                and baseline[1] - candidate[1] <= limits["max_fact_regression"])
    return checks, metrics


def qualify_preprocessing_candidate(*, reports, report_sha256, identities, pipeline_sha256,
                                    contract_version, schema_sha256, target, limits,
                                    export_manifest, export_manifest_sha256,
                                    draft_receipt=None, draft_receipt_sha256=None, draft_report=None, draft_identity=None, holdout=None):
    """Recompute paired metrics from pinned local evidence. Never activates.

    Pins and identities must come from the operator's reviewed runtime records.
    Content hashes detect changes and do not authenticate the measurement owner.
    """
    if target not in ("qwen35_4b_q4_dflash2", "gemma4_e2b_qat_q4"):
        raise ValueError("unsupported target")
    if not isinstance(contract_version, str) or not contract_version.strip():
        raise ValueError("contract version required")
    if any(not isinstance(value, str) or not _SHA.fullmatch(value)
           for value in (pipeline_sha256, schema_sha256)):
        raise ValueError("exact pipeline and schema identities required")
    if not isinstance(identities, dict) or set(identities) != {"baseline", "candidate"}:
        raise ValueError("paired identities required")
    for identity in identities.values():
        if (not isinstance(identity, dict) or set(identity) != _IDENTITY
                or any(not isinstance(v, str) or not _SHA.fullmatch(v) for v in identity.values())):
            raise ValueError("invalid runtime identity")
    expected_export = {"qwen35_4b_q4_dflash2": ("qwen_preprocessing_q4_export.v1", "Q4_K_M"),
                       "gemma4_e2b_qat_q4": ("gemma_qat_q4_export.v1", "Q4_0")}[target]
    if (not isinstance(export_manifest, dict) or not isinstance(export_manifest_sha256, str)
            or not _SHA.fullmatch(export_manifest_sha256) or _digest(export_manifest) != export_manifest_sha256
            or export_manifest.get("schema") != expected_export[0]
            or export_manifest.get("status") != "exported_unqualified"
            or export_manifest.get("data_class") not in ("synthetic-fixture", "operator-reviewed-local")
            or export_manifest.get("gguf_sha256") != identities["candidate"]["artifact_sha256"]
            or not isinstance(export_manifest.get("tensor_inspection"), dict)
            or export_manifest["tensor_inspection"].get("target") != expected_export[1]
            or not export_manifest["tensor_inspection"].get("decoder_types")
            or export_manifest.get("qualified") is not False or export_manifest.get("activated") is not False
            or not isinstance(export_manifest.get("training_receipt_sha256"), str)
            or not _SHA.fullmatch(export_manifest["training_receipt_sha256"])):
        raise ValueError("export manifest must bind the exact unqualified quantized candidate")
    decoder_types = set(export_manifest["tensor_inspection"]["decoder_types"])
    allowed, required = ({"12", "14"}, "12") if expected_export[1] == "Q4_K_M" else ({"2"}, "2")
    if not decoder_types <= allowed or required not in decoder_types:
        raise ValueError("export decoder tensors do not match target quantization")
    if identities["baseline"]["hardware_sha256"] != identities["candidate"]["hardware_sha256"]:
        raise ValueError("hardware must match")
    if (not isinstance(reports, list) or not reports or not isinstance(report_sha256, list)
            or len(reports) != len(report_sha256)):
        raise ValueError("pinned paired reports required")
    names = ("min_exact_rate", "min_schema_rate", "min_completion_rate", "min_fact_recall",
             "max_exact_regression", "max_fact_regression", "max_p95_ms", "max_ram_bytes",
             "max_vram_bytes", "min_cases_per_language_phase")
    if not isinstance(limits, dict) or any(name not in limits for name in names):
        raise ValueError("explicit quality and resource limits required")
    for name in names:
        _number(limits[name], name, positive=name in ("min_exact_rate", "min_schema_rate",
            "min_completion_rate", "min_fact_recall", "max_p95_ms", "max_ram_bytes", "min_cases_per_language_phase"))
    if (any(limits[name] > 1 for name in names[:6])
            or type(limits["min_cases_per_language_phase"]) is not int):
        raise ValueError("invalid quality limits")
    arms = {"baseline": {}, "candidate": {}}
    holdout_identity = None
    speculation_dataset = None
    for report, pin in zip(reports, report_sha256, strict=True):
        if not isinstance(pin, str) or not _SHA.fullmatch(pin) or _digest(report) != pin:
            raise ValueError("paired report digest mismatch")
        if (not isinstance(report, dict) or report.get("schema") != "local-ai-hub-preprocessing-paired-v1"
                or report.get("identities") != identities or report.get("pipeline_manifest_sha256") != pipeline_sha256
                or report.get("contract_version") != contract_version
                or report.get("output_schema_sha256") != schema_sha256
                or report.get("evidence_class") not in ("synthetic-fixture", "operator-reviewed-local")
                or report.get("activation_eligible") is not False):
            raise ValueError("paired report identity mismatch")
        identity = report.get("holdout_identity_sha256")
        if not isinstance(identity, str) or not _SHA.fullmatch(identity):
            raise ValueError("exact holdout identity required")
        if holdout_identity is None:
            holdout_identity = identity
        elif identity != holdout_identity:
            raise ValueError("paired reports must use the same holdout")
        dataset = report.get("speculation_dataset_sha256")
        if not isinstance(dataset, str) or not _SHA.fullmatch(dataset):
            raise ValueError("exact speculation dataset identity required")
        if speculation_dataset is None:
            speculation_dataset = dataset
        elif speculation_dataset != dataset:
            raise ValueError("paired reports must use the same speculation dataset")
        cases = report.get("cases")
        if not isinstance(cases, dict) or set(cases) != set(arms):
            raise ValueError("paired cases required")
        left, right = cases["baseline"], cases["candidate"]
        if not isinstance(left, list) or not isinstance(right, list) or not left or len(left) != len(right):
            raise ValueError("paired cases must align")
        test_count = report.get("split_counts", {}).get("test")
        if type(test_count) is not int or test_count < 1 or len({c.get("id") for c in left if isinstance(c, dict)}) != test_count:
            raise ValueError("report must cover the entire approved test split")
        for baseline, candidate in zip(left, right, strict=True):
            if not isinstance(baseline, dict) or not isinstance(candidate, dict):
                raise ValueError("invalid paired case")
            for key in ("id", "language", "phase", "input_sha256", "required_fact_count"):
                if baseline.get(key) != candidate.get(key):
                    raise ValueError("paired case inputs differ")
            for arm, case in (("baseline", baseline), ("candidate", candidate)):
                if (not isinstance(case.get("id"), str) or not case["id"]
                        or case.get("language") not in ("cs", "en", "other")
                        or case.get("phase") not in ("cold", "warm")
                        or any(not isinstance(case.get(key), str) or not _SHA.fullmatch(case[key])
                               for key in ("input_sha256", "output_sha256"))
                        or any(type(case.get(key)) is not bool for key in ("complete", "schema_pass", "exact_match"))
                        or type(case.get("required_fact_count")) is not int or case["required_fact_count"] < 1
                        or type(case.get("required_fact_hits")) is not int
                        or not 0 <= case["required_fact_hits"] <= case["required_fact_count"]):
                    raise ValueError("invalid case measurements")
                for key in ("elapsed_ms", "ram_bytes", "vram_bytes", "output_tokens"):
                    _number(case.get(key), key, positive=key == "elapsed_ms")
                if not float(case["output_tokens"]).is_integer():
                    raise ValueError("output_tokens must be an integer")
                for key in ("ttft_ms", "prefill_ms"):
                    if case.get(key) is not None and _number(case[key], key) > case["elapsed_ms"]:
                        raise ValueError("inconsistent runtime timing")
                key = (case["id"], case["phase"])
                if key in arms[arm]:
                    raise ValueError("duplicate measured case")
                arms[arm][key] = case
    keys = set(arms["baseline"])
    if not keys or keys != set(arms["candidate"]):
        raise ValueError("paired case coverage mismatch")
    cold = {rid for rid, phase in keys if phase == "cold"}
    warm = {rid for rid, phase in keys if phase == "warm"}
    if not cold or cold != warm:
        raise ValueError("cold and warm measurements must cover identical cases")
    if any(arms["candidate"][(rid, "cold")]["language"] != arms["candidate"][(rid, "warm")]["language"]
           for rid in cold):
        raise ValueError("case language changed between phases")
    for language in ("cs", "en"):
        for phase in ("cold", "warm"):
            count = sum(c["language"] == language and c["phase"] == phase for c in arms["candidate"].values())
            if count < limits["min_cases_per_language_phase"]:
                raise ValueError("insufficient language or phase coverage")
    metrics = {}
    for arm, values in arms.items():
        rows = list(values.values())
        elapsed = sorted(c["elapsed_ms"] for c in rows)
        metrics[arm] = {
            "cases": len(rows),
            "schema_rate": sum(c["schema_pass"] for c in rows) / len(rows),
            "completion_rate": sum(c["complete"] for c in rows) / len(rows),
            "exact_rate": sum(c["complete"] and c["schema_pass"] and c["exact_match"] for c in rows) / len(rows),
            "fact_recall": sum(c["required_fact_hits"] for c in rows if c["complete"] and c["schema_pass"]) /
                           sum(c["required_fact_count"] for c in rows),
            "p95_ms": elapsed[math.ceil(.95 * len(elapsed)) - 1],
            "peak_ram_bytes": max(c["ram_bytes"] for c in rows),
            "peak_vram_bytes": max(c["vram_bytes"] for c in rows),
            **_timing_metrics(rows),
        }
    b, c = metrics["baseline"], metrics["candidate"]
    checks = {"exact": c["exact_rate"] >= limits["min_exact_rate"],
              "schema": c["schema_rate"] >= limits["min_schema_rate"],
              "completion": c["completion_rate"] >= limits["min_completion_rate"],
              "facts": c["fact_recall"] >= limits["min_fact_recall"],
              "exact_regression": b["exact_rate"] - c["exact_rate"] <= limits["max_exact_regression"],
              "fact_regression": b["fact_recall"] - c["fact_recall"] <= limits["max_fact_regression"],
              "latency": c["p95_ms"] <= limits["max_p95_ms"],
              "ram": c["peak_ram_bytes"] <= limits["max_ram_bytes"],
              "vram": c["peak_vram_bytes"] <= limits["max_vram_bytes"]}
    timing_limits = ("max_p95_ttft_ms", "max_p95_prefill_ms", "min_e2e_tokens_per_second")
    reviewed_reports = any(report["evidence_class"] == "operator-reviewed-local" for report in reports)
    if reviewed_reports or any(name in limits for name in timing_limits):
        for name in timing_limits:
            _number(limits.get(name), name, positive=True)
        for key in ("p95_ttft_ms", "p95_prefill_ms"):
            checks[key] = (all(metrics[arm][key] is not None for arm in metrics)
                           and c[key] <= limits["max_" + key])
        checks["e2e_throughput"] = (c["e2e_tokens_per_second"] >= limits["min_e2e_tokens_per_second"])
    subgroup = {}
    for language in ("cs", "en"):
        for phase in ("cold", "warm"):
            key = f"{language}/{phase}"
            group_metrics = {}
            for arm, values in arms.items():
                rows = [c for c in values.values() if c["language"] == language and c["phase"] == phase]
                group_metrics[arm] = {
                    "exact_rate": sum(c["complete"] and c["schema_pass"] and c["exact_match"] for c in rows) / len(rows),
                    "fact_recall": sum(c["required_fact_hits"] for c in rows if c["complete"] and c["schema_pass"]) /
                                   sum(c["required_fact_count"] for c in rows),
                    "p95_ms": sorted(c["elapsed_ms"] for c in rows)[math.ceil(.95 * len(rows)) - 1],
                    **_timing_metrics(rows)}
            subgroup[key] = group_metrics
            gb, gc = group_metrics["baseline"], group_metrics["candidate"]
            checks[f"{key}/exact"] = (gc["exact_rate"] >= limits["min_exact_rate"]
                and gb["exact_rate"] - gc["exact_rate"] <= limits["max_exact_regression"])
            checks[f"{key}/facts"] = (gc["fact_recall"] >= limits["min_fact_recall"]
                and gb["fact_recall"] - gc["fact_recall"] <= limits["max_fact_regression"])
            checks[f"{key}/latency"] = gc["p95_ms"] <= limits["max_p95_ms"]
            if reviewed_reports or any(name in limits for name in timing_limits):
                for metric in ("p95_ttft_ms", "p95_prefill_ms"):
                    checks[f"{key}/{metric}"] = (gb[metric] is not None and gc[metric] is not None
                                                 and gc[metric] <= limits["max_" + metric])
                checks[f"{key}/throughput"] = gc["e2e_tokens_per_second"] >= limits["min_e2e_tokens_per_second"]
    if target == "qwen35_4b_q4_dflash2":
        if (not isinstance(draft_receipt, dict) or not isinstance(draft_receipt_sha256, str)
                or not _SHA.fullmatch(draft_receipt_sha256) or _digest(draft_receipt) != draft_receipt_sha256
                or draft_receipt.get("schema") != "dflash2-measurement-v1"
                or draft_receipt.get("draft_family") != "DFlash2"
                or draft_receipt.get("candidate_identity") != identities["candidate"]
                or draft_receipt.get("pipeline_sha256") != pipeline_sha256
                or draft_receipt.get("case_ids_sha256") != _digest(sorted(cold))
                or not isinstance(draft_receipt.get("draft_sha256"), str)
                or not _SHA.fullmatch(draft_receipt["draft_sha256"])):
            raise ValueError("DFlash2 measurement must bind the exact candidate and dataset")
        from .reviewed_qwen_speculation import derive_dflash_receipt, validate_phase_evidence

        if not isinstance(draft_report, dict):
            raise ValueError("native speculation report required")
        identity_keys = {"target_sha256", "draft_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256"}
        if (not isinstance(draft_identity, dict) or set(draft_identity) != identity_keys
                or any(not isinstance(value, str) or not _SHA.fullmatch(value) for value in draft_identity.values())
                or draft_identity["target_sha256"] != identities["candidate"]["artifact_sha256"]
                or any(draft_identity[key] != identities["candidate"][key]
                       for key in ("runtime_sha256", "hardware_sha256", "generation_sha256"))
                or draft_report.get("identity") != draft_identity
                or draft_receipt.get("draft_sha256") != draft_identity["draft_sha256"]):
            raise ValueError("draft identity differs from pinned target, runtime or draft")
        if any(report["evidence_class"] != draft_report.get("evidence_class") for report in reports):
            raise ValueError("draft evidence class differs from paired reports")
        validate_phase_evidence(draft_report)
        derived = derive_dflash_receipt(draft_report, candidate_identity=identities["candidate"],
            metadata={"pipeline_manifest_sha256": pipeline_sha256, "holdout_identity_sha256": holdout_identity,
                      "speculation_dataset_sha256": speculation_dataset, "output_schema_sha256": schema_sha256},
            case_ids=sorted(cold))
        if derived != draft_receipt:
            raise ValueError("draft receipt differs from native speculation report")
        if any(row["language"] != arms["candidate"][(row["case_id"], "cold")]["language"]
               for row in draft_report["rows"]):
            raise ValueError("draft language coverage mismatch")
        for row in draft_report["rows"]:
            for mode in ("target_only", "with_draft"):
                values = row[mode]
                _number(values.get("elapsed_ms"), "draft elapsed_ms", positive=True)
                for phase in ("cold", "warm"):
                    paired = arms["candidate"][(row["case_id"], phase)]
                    if values["score"]["required_fact_total"] != paired["required_fact_count"]:
                        raise ValueError("draft fact workload differs from paired reports")

        for group, quality in [("all", derived["quality"]), *derived["quality_by_language"].items()]:
            plain, speculative = quality["target_only"], quality["with_draft"]
            checks[f"draft/{group}/quality"] = (
                speculative["schema_rate"] >= limits["min_schema_rate"]
                and speculative["completion_rate"] >= limits["min_completion_rate"]
                and speculative["exact_rate"] >= limits["min_exact_rate"]
                and speculative["fact_recall"] >= limits["min_fact_recall"]
                and plain["exact_rate"] - speculative["exact_rate"] <= limits["max_exact_regression"]
                and plain["fact_recall"] - speculative["fact_recall"] <= limits["max_fact_regression"])
        proposed = _number(draft_receipt.get("proposed_tokens"), "proposed_tokens", positive=True)
        accepted = _number(draft_receipt.get("accepted_tokens"), "accepted_tokens")
        if type(proposed) is not int or type(accepted) is not int or accepted > proposed:
            raise ValueError("invalid draft token counts")
        acceptance = accepted / proposed
        speedup = (sum(row["target_only"]["elapsed_ms"] for row in draft_report["rows"])
                   / sum(row["with_draft"]["elapsed_ms"] for row in draft_report["rows"]))
        minimum = _number(limits.get("min_draft_acceptance"), "min_draft_acceptance", positive=True)
        speed_min = _number(limits.get("min_draft_speedup"), "min_draft_speedup", positive=True)
        if minimum > 1 or speed_min < 1:
            raise ValueError("invalid draft acceptance limit")
        checks["draft_acceptance"] = acceptance >= minimum
        checks["draft_speedup"] = speedup >= speed_min
        checks["draft_vram"] = _number(draft_receipt.get("peak_vram_bytes"), "draft VRAM") <= limits["max_vram_bytes"]
        draft = {"acceptance": acceptance, "speedup": speedup, "receipt_sha256": draft_receipt_sha256}
    else:
        if any(value is not None for value in (draft_receipt, draft_receipt_sha256, draft_report, draft_identity)):
            raise ValueError("Gemma does not use a DFlash2 draft")
        draft = None
    holdout_verified = False
    long_metrics = {}
    if holdout is not None:
        from .preprocessing_holdout_adapter import verify_preprocessing_holdout_reports

        if not isinstance(holdout, dict) or set(holdout) != {"manifest", "annotations", "output_schema"}:
            raise ValueError("reviewed holdout inputs required")
        verify_preprocessing_holdout_reports(
            **holdout, reports=reports,
            evidence_class="operator-reviewed-local" if any(
                report["evidence_class"] == "operator-reviewed-local" for report in reports
            ) else "synthetic-fixture",
        )
        holdout_verified = True
        if reviewed_reports:
            from .preprocessing_holdout_adapter import prepare_reviewed_preprocessing_holdout

            verified_cases, _ = prepare_reviewed_preprocessing_holdout(
                **holdout, evidence_class="operator-reviewed-local")
            long_checks, long_metrics = _long_context_checks(verified_cases, arms, limits)
            checks.update(long_checks)
    if contract_version.startswith("file-card:"):
        from local_ai_hub.teacher_file_card_contract import file_card_schema_for_contract
        from local_ai_hub.preprocessing_file_card_benchmark import verify_file_card_grounding
        from .preprocessing_holdout_adapter import prepare_reviewed_preprocessing_holdout

        if not holdout_verified or holdout["output_schema"] != file_card_schema_for_contract(contract_version):
            raise ValueError("reviewed file-card holdout and exact schema required")
        thresholds = ("min_grounding_rate", "min_reference_claim_precision", "min_reference_claim_recall")
        if any(name not in limits or _number(limits[name], name) > 1 for name in thresholds):
            raise ValueError("explicit file-card grounding limits required")
        cases, _ = prepare_reviewed_preprocessing_holdout(
            **holdout, evidence_class=reports[0]["evidence_class"])
        for index, report in enumerate(reports):
            candidate_metrics = verify_file_card_grounding(report, cases, contract_version)["candidate"]
            for language, values in candidate_metrics["by_language"].items():
                for metric, threshold in zip(("grounding_rate", "reference_claim_precision",
                                              "reference_claim_recall"), thresholds, strict=True):
                    value = values[metric]
                    checks[f"file_card/{index}/{language}/{metric}"] = value is not None and value >= limits[threshold]
    reviewed = (holdout_verified and export_manifest["data_class"] == "operator-reviewed-local"
                and all(report["evidence_class"] == "operator-reviewed-local" for report in reports))
    if draft_receipt is not None:
        reviewed = reviewed and draft_receipt.get("evidence_class") == "operator-reviewed-local"
    return {"schema": "preprocessing-candidate-qualification-v1", "target": target,
            "pipeline_sha256": pipeline_sha256, "holdout_identity_sha256": holdout_identity,
            "contract_version": contract_version,
            "schema_sha256": schema_sha256, "export_manifest_sha256": export_manifest_sha256,
            "identities": identities, "report_sha256": report_sha256,
            "metrics": metrics, "by_language_phase": subgroup, "by_long_context": long_metrics,
            "checks": checks, "draft": draft,
            "recommendation": "shadow_candidate" if reviewed and all(checks.values()) else "retain_baseline",
            "holdout_content_verified": holdout_verified,
            "activation_eligible": False, "activation": "not_performed",
            "trust_class": "local-content-bound-not-authenticated"}


def qualify_verified_preprocessing_candidate(*, export_directory, export_file_sha256,
                                            training_receipt_sha256, model_store=None, **request):
    """Verify local export bytes before evaluating reviewed qualification evidence."""
    from .export_nomic_q5 import MODEL_STORE
    from .verify_preprocessing_export import verify_preprocessing_export

    manifest = verify_preprocessing_export(directory=export_directory, target=request["target"],
        manifest_sha256=export_file_sha256, training_receipt_sha256=training_receipt_sha256,
        model_store=MODEL_STORE if model_store is None else model_store)
    if request.get("export_manifest") != manifest:
        raise ValueError("qualification manifest differs from verified export")
    result = qualify_preprocessing_candidate(**request)
    return {**result, "export_files_verified": True}


def main():
    """Evaluate an operator-supplied local qualification request."""
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path, help="Local JSON qualification request")
    parser.add_argument("--export-directory", type=Path)
    parser.add_argument("--export-file-sha256")
    parser.add_argument("--training-receipt-sha256")
    args = parser.parse_args()

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError("non-finite JSON number")

    try:
        request = json.loads(args.request.read_text(encoding="utf-8"),
                             object_pairs_hook=unique_object, parse_constant=reject_constant)
        if not isinstance(request, dict):
            raise ValueError("qualification request must be an object")
        pins = (args.export_directory, args.export_file_sha256, args.training_receipt_sha256)
        if any(value is not None for value in pins):
            if not all(value is not None for value in pins):
                raise ValueError("all export verification arguments are required")
            result = qualify_verified_preprocessing_candidate(export_directory=args.export_directory,
                export_file_sha256=args.export_file_sha256,
                training_receipt_sha256=args.training_receipt_sha256, **request)
        else:
            if request.get("export_manifest", {}).get("data_class") == "operator-reviewed-local":
                raise ValueError("reviewed qualification requires verified export files")
            result = qualify_preprocessing_candidate(**request)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(2, f"qualification failed: {exc}\n")


if __name__ == "__main__":
    main()
