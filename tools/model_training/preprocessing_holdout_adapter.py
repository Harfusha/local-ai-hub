"""Bind paired preprocessing measurements to an approved pipeline holdout."""
from __future__ import annotations

from typing import Mapping

from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest
from .pipeline_export import export_preprocessing_sft_rows
from local_ai_hub.preprocessing_paired_benchmark import _digest, _field, _strict_json, run_paired_preprocessing


def prepare_reviewed_preprocessing_holdout(*, manifest, annotations, output_schema, evidence_class="unverified"):
    """Prepare approved test cases with field-level source evidence."""
    validate_pipeline_manifest(manifest, task_type="preprocessing")
    if evidence_class == "operator-reviewed-local":
        for row in manifest["examples"]:
            provenance = row["sample"].get("provenance", {})
            source = provenance.get("source", "")
            if (provenance.get("synthetic") is True or provenance.get("evidence_class") == "synthetic-fixture"
                    or isinstance(source, str) and source.casefold().startswith("synthetic")):
                raise ValueError("synthetic holdout cannot be operator-reviewed evidence")
    splits = export_preprocessing_sft_rows(manifest)
    versions = {row["contract_version"] for rows in splits.values() for row in rows}
    if len(versions) != 1:
        raise ValueError("paired holdout requires one preprocessing contract version")
    test = splits["test"]
    if not isinstance(annotations, Mapping) or set(annotations) != {row["id"] for row in test}:
        raise ValueError("annotations must cover exactly the approved test records")
    cases = []
    for row in test:
        annotation = annotations[row["id"]]
        if (not isinstance(annotation, Mapping) or set(annotation) != {"language", "phase", "evidence"}
                or not isinstance(annotation["evidence"], list) or not annotation["evidence"]):
            raise ValueError("explicit language, phase and field evidence required")
        expected = _strict_json(row["expected"])
        if not isinstance(expected, dict):
            raise ValueError("approved output must be a JSON object")
        grounded = row["label_provenance"]["teacher"]["evidence"]
        seen_fields = set()
        for item in annotation["evidence"]:
            if (not isinstance(item, Mapping) or set(item) != {"field", "start", "end", "quote"}
                    or not isinstance(item["field"], str) or not item["field"]
                    or item["field"] in seen_fields
                    or not any(all(span.get(key) == item[key] for key in ("start", "end", "quote"))
                               for span in grounded)):
                raise ValueError("field annotation differs from approved source evidence")
            _field(expected, item["field"])
            seen_fields.add(item["field"])
        cases.append({"id": row["id"], "source": row["source_text"], "messages": row["messages"],
                      "language": annotation["language"], "phase": annotation["phase"],
                      "expected": expected, "evidence": annotation["evidence"]})
    # Bind cold and warm runs to the same prompts, answers and evidence.
    # Phase is deliberately excluded so the same holdout can be measured twice.
    holdout_identity = _digest({
        "pipeline_manifest_sha256": manifest["sha256"],
        "output_schema": output_schema,
        "cases": sorted(({key: value for key, value in case.items() if key != "phase"}
                         for case in cases), key=lambda case: case["id"]),
    })
    metadata = {"holdout_identity_sha256": holdout_identity,
                "speculation_dataset_sha256": _digest(speculation_judgments(cases)),
                "output_schema_sha256": _digest(output_schema),
                "pipeline_manifest_sha256": manifest["sha256"], "contract_version": versions.pop(),
                "annotation_sha256": _digest(dict(annotations)),
                "split_counts": {name: len(rows) for name, rows in splits.items()}}
    return cases, metadata


def verify_preprocessing_holdout_reports(*, manifest, annotations, output_schema, reports, evidence_class):
    """Rebuild the approved holdout and bind every reported case to its prompt."""
    cases, metadata = prepare_reviewed_preprocessing_holdout(
        manifest=manifest, annotations=annotations, output_schema=output_schema, evidence_class=evidence_class)
    expected = {case["id"]: case for case in cases}
    for report in reports:
        for key in ("holdout_identity_sha256", "speculation_dataset_sha256", "output_schema_sha256",
                    "pipeline_manifest_sha256", "contract_version", "split_counts"):
            if report.get(key) != metadata[key]:
                raise ValueError(f"reviewed holdout {key} mismatch")
        arms = report.get("cases")
        if not isinstance(arms, Mapping) or set(arms) != {"baseline", "candidate"}:
            raise ValueError("reviewed holdout paired cases required")
        for rows in arms.values():
            if not isinstance(rows, list) or len(rows) != len(expected):
                raise ValueError("reviewed holdout case coverage mismatch")
            seen = set()
            for row in rows:
                if not isinstance(row, Mapping) or row.get("id") not in expected or row["id"] in seen:
                    raise ValueError("reviewed holdout case identity mismatch")
                seen.add(row["id"])
                case = expected[row["id"]]
                if row.get("phase") not in ("cold", "warm") or row.get("language") != case["language"]:
                    raise ValueError("reviewed holdout case language or phase mismatch")
                prompt = {key: case[key] for key in ("id", "language", "messages")}
                prompt["phase"] = row["phase"]
                if row.get("input_sha256") != _digest(prompt) or row.get("required_fact_count") != len(case["evidence"]):
                    raise ValueError("reviewed holdout case input mismatch")


def speculation_judgments(cases):
    return [{key: case[key] for key in ("id", "messages", "language", "expected")} | {
        "required_facts": [{"field": item["field"], "value": _field(case["expected"], item["field"])}
                           for item in case["evidence"]]} for case in cases]


def run_reviewed_preprocessing_holdout(*, manifest, annotations, output_schema, identities,
                                       admitted, execute, evidence_class="unverified"):
    """Measure approved test cases. The runtime sees prompts without judgments."""
    cases, metadata = prepare_reviewed_preprocessing_holdout(
        manifest=manifest, annotations=annotations, output_schema=output_schema, evidence_class=evidence_class)
    result = run_paired_preprocessing(cases=cases, output_schema=output_schema, identities=identities,
                                      admitted=admitted, execute=execute, evidence_class=evidence_class)
    return {**result, **metadata}


def run_reviewed_file_card_holdout(*, manifest, annotations, contract, identities,
                                   admitted, execute, evidence_class="unverified"):
    """Measure approved file cards with source-quote and reference-claim scoring."""
    from local_ai_hub.teacher_file_card_contract import file_card_schema_for_contract
    from local_ai_hub.preprocessing_file_card_benchmark import run_paired_file_card_preprocessing

    schema = file_card_schema_for_contract(contract)
    if schema is None:
        raise ValueError("supported file-card contract required")
    cases, metadata = prepare_reviewed_preprocessing_holdout(
        manifest=manifest, annotations=annotations, output_schema=schema, evidence_class=evidence_class)
    if metadata["contract_version"] != contract:
        raise ValueError("file-card holdout contract mismatch")
    result = run_paired_file_card_preprocessing(
        cases=cases, contract=contract, identities=identities, admitted=admitted,
        execute=execute, evidence_class=evidence_class)
    grounding = {key: value for key, value in result.items() if key != "paired_report"}
    return {**result["paired_report"], **metadata, "file_card_grounding": grounding}
