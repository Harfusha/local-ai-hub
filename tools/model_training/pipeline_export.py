"""Convert approved shared-pipeline examples to preprocessing SFT rows."""

from __future__ import annotations

import argparse
import hashlib
import json
import ntpath
import os
import posixpath
import tempfile
from pathlib import Path
from typing import Any, Mapping


def _source_matches_original(text: str, original_hash: str, styles: Any) -> bool:
    """Verify UTF-8 bytes before accepting a normalized file-card source."""
    def digest(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    if "\r" in text:
        return False
    if styles is None:
        # Older captures can be verified when newline style was uniform.
        return any(digest(text.replace("\n", ending)) == original_hash for ending in ("\n", "\r\n", "\r"))
    if (type(styles) is not str or len(styles) != text.count("\n")
            or any(style not in "LCR" for style in styles)):
        return False
    pieces = text.split("\n")
    endings = {"L": "\n", "C": "\r\n", "R": "\r"}
    original = "".join(piece + endings[style] for piece, style in zip(pieces, styles)) + pieces[-1]
    return digest(original) == original_hash


def _portable_provenance(value: Any) -> Any:
    """Drop local path fields and absolute path values from exported provenance."""
    if isinstance(value, Mapping):
        cleaned = {}
        for key, item in value.items():
            if not isinstance(key, str):
                continue
            normalized = key.casefold().replace("-", "_")
            if (normalized in {"path", "root", "directory", "dir"}
                    or normalized.endswith(("_path", "_root", "_directory", "_dir"))):
                continue
            if isinstance(item, str) and (Path(item).is_absolute() or ntpath.isabs(item) or posixpath.isabs(item)):
                continue
            cleaned[key] = _portable_provenance(item)
        return cleaned
    if isinstance(value, list):
        return [
            _portable_provenance(item) for item in value
            if not isinstance(item, str)
            or not (Path(item).is_absolute() or ntpath.isabs(item) or posixpath.isabs(item))
        ]
    return value


def validate_preprocessing_data_class(manifest: Mapping[str, Any], data_class: str) -> None:
    """Bind the declared data class to every sealed example's provenance."""
    from local_ai_hub.pipeline_manifest_validation import require_forward_available, validate_pipeline_manifest

    if data_class not in ("synthetic-fixture", "operator-reviewed-local"):
        raise ValueError("explicit preprocessing data class required")
    validate_pipeline_manifest(manifest, task_type="preprocessing")
    for row in manifest["examples"]:
        provenance = row["sample"].get("provenance")
        if not isinstance(provenance, Mapping):
            raise ValueError("preprocessing source provenance required")
        source = provenance.get("source")
        if not isinstance(source, str) or not source.strip():
            raise ValueError("preprocessing source identity required")
        synthetic = (provenance.get("synthetic") is True
                     or provenance.get("evidence_class") == "synthetic-fixture"
                     or source.strip().casefold().startswith("synthetic"))
        if data_class == "operator-reviewed-local" and synthetic:
            raise ValueError("synthetic data cannot be reclassified as operator-reviewed")
        if data_class == "synthetic-fixture" and not synthetic:
            raise ValueError("synthetic-fixture requires explicit synthetic provenance")
    if data_class == "operator-reviewed-local":
        require_forward_available(manifest)


def export_preprocessing_sft_rows(manifest: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Export only approved, grounded preprocessing labels; preserve split groups."""
    if not isinstance(manifest, Mapping) or manifest.get("task_type") != "preprocessing":
        raise ValueError("pipeline manifest must target preprocessing")
    examples = manifest.get("examples")
    if not isinstance(examples, list):
        raise ValueError("pipeline manifest examples must be a list")

    result: dict[str, list[dict[str, Any]]] = {"train": [], "dev": [], "test": []}
    for index, example in enumerate(examples, start=1):
        prefix = f"pipeline example {index}"
        if not isinstance(example, Mapping) or example.get("split") not in result:
            raise ValueError(f"{prefix} has invalid split or shape")
        events = example.get("events")
        if not isinstance(events, list) or not any(
            isinstance(event, Mapping) and event.get("stage") == "approved" for event in events
        ):
            raise ValueError(f"{prefix} is not human approved")
        candidates = [
            event for event in events
            if isinstance(event, Mapping) and event.get("stage") == "candidate"
            and event.get("teacher_verified") is True
        ]
        if not candidates:
            raise ValueError(f"{prefix} has no verified teacher correction")
        candidate = candidates[-1]
        approvals = [event for event in events if isinstance(event, Mapping) and event.get("stage") == "approved"]
        approval = approvals[-1]
        if not all(isinstance(approval.get(key), str) and approval[key].strip()
                   for key in ("reviewer", "reason", "label")):
            raise ValueError(f"{prefix} lacks an explicit human review")
        try:
            approved_label = json.loads(approval["label"])
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{prefix} approved label must be structured JSON") from exc
        sample = example.get("sample")
        input_value = sample.get("input") if isinstance(sample, Mapping) else None
        source_text = input_value.get("source") if isinstance(input_value, Mapping) else None
        if not isinstance(source_text, str) or not source_text:
            raise ValueError(f"{prefix} has no exact source text")
        from local_ai_hub.training_teacher import validate_teacher_proposal

        chosen = approval.get("approved_proposal")
        if not isinstance(chosen, Mapping):
            raise ValueError(f"{prefix} approved proposal lacks human review receipt")
        if chosen is not None:
            from local_ai_hub.teacher_independent_review import _digest

            receipt = approval.get("review_receipt")
            decision = approval.get("decision")
            hashes = receipt.get("proposal_sha256") if isinstance(receipt, Mapping) else None
            if (approval.get("human_approved") is not True or decision not in ("primary", "secondary")
                    or not isinstance(hashes, list) or len(hashes) != 2 or not isinstance(chosen, Mapping)
                    or receipt.get("status") not in ("agreement", "disagreement")
                    or _digest(dict(chosen)) != hashes[0 if decision == "primary" else 1]
                    or chosen.get("example_id") != example.get("record_id")
                    or chosen.get("task") != "preprocessing"
                    or not validate_teacher_proposal(chosen, source_text=source_text).verified):
                raise ValueError(f"{prefix} approved proposal is not bound to verified review")
            candidate = {**chosen, "proposal_schema_version": chosen.get("schema_version"),
                         "validator_version": candidate.get("validator_version")}
        if candidate.get("task") != "preprocessing":
            raise ValueError(f"{prefix} teacher correction belongs to another task or lacks task identity")

        proposal = {"schema_version": candidate.get("proposal_schema_version"),
                    "example_id": example.get("record_id"), "task": candidate.get("task"),
                    **{key: candidate.get(key) for key in ("input", "raw_output", "ideal_output", "label",
                                                           "reason", "confidence", "teacher", "evidence")}}
        if (not validate_teacher_proposal(proposal, source_text=source_text).verified
                or proposal["input"].get("contract_version") != sample.get("contract_version")):
            raise ValueError(f"{prefix} fails source-bound teacher validation")
        if candidate.get("label") != approved_label:
            raise ValueError(f"{prefix} approved label differs from selected proposal")
        from local_ai_hub.preprocessing_paired_benchmark import _strict_json

        try:
            output_label = _strict_json(candidate.get("ideal_output"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{prefix} corrected output must be strict JSON") from exc
        if output_label != approved_label:
            raise ValueError(f"{prefix} corrected output differs from approved label")
        if isinstance(candidate.get("input"), Mapping) and candidate["input"].get("source") != source_text:
            raise ValueError(f"{prefix} approved input differs from captured source")
        ideal_output = candidate.get("ideal_output")
        teacher = candidate.get("teacher")
        evidence = candidate.get("evidence")
        confidence = candidate.get("confidence")
        if not isinstance(ideal_output, str) or not ideal_output.strip():
            raise ValueError(f"{prefix} has no corrected output")
        if not isinstance(teacher, Mapping) or not isinstance(evidence, list) or not evidence:
            raise ValueError(f"{prefix} lacks teacher identity or grounding evidence")
        if type(confidence) not in {int, float} or not 0 <= confidence <= 1:
            raise ValueError(f"{prefix} has invalid teacher confidence")
        from local_ai_hub.teacher_file_card_contract import validate_file_card_proposal

        contract = sample.get("contract_version", input_value.get("contract_version"))
        if isinstance(contract, str) and validate_file_card_proposal(
            contract, ideal_output, candidate.get("label"), evidence, source_text
        ):
            raise ValueError(f"{prefix} approved file card fails its source contract")
        digest = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
        model_id = teacher.get("model_id", teacher.get("model"))
        revision = teacher.get("revision")
        validator_version = candidate.get("validator_version")
        if not all(isinstance(value, str) and value.strip() for value in (model_id, revision, validator_version)):
            raise ValueError(f"{prefix} lacks exact teacher and validator versions")
        if any(
            not isinstance(item, Mapping)
            or type(item.get("start")) is not int
            or type(item.get("end")) is not int
            or item["start"] < 0
            or item["end"] <= item["start"]
            or source_text[item["start"]:item["end"]] != item.get("quote")
            for item in evidence
        ):
            raise ValueError(f"{prefix} teacher evidence does not match exact source offsets")

        provenance = sample.get("provenance") if isinstance(sample, Mapping) else None
        if not isinstance(provenance, Mapping) or not provenance:
            raise ValueError(f"{prefix} has no source provenance")
        contract_version = sample.get("contract_version", input_value.get("contract_version"))
        model_version = sample.get("model_version", provenance.get("model_version"))
        if ("model_version" in sample and "model_version" in provenance
                and sample["model_version"] != provenance["model_version"]):
            raise ValueError(f"{prefix} conflicting model versions")
        provenance = dict(provenance)
        original_hash = provenance.get("source_sha256")
        if provenance.get("source") == "preprocess_file_card":
            if (type(original_hash) is not str or len(original_hash) != 64
                    or any(c not in "0123456789abcdef" for c in original_hash)
                    or not _source_matches_original(source_text, original_hash, provenance.get("source_newline_styles"))):
                raise ValueError(f"{prefix} source provenance hash differs from captured text")
            if original_hash != digest:
                provenance["original_source_sha256"] = original_hash
                provenance["source_sha256"] = digest
                provenance["source_normalization"] = "utf8_newlines_lf_v1"
        elif original_hash is not None and original_hash != digest:
            raise ValueError(f"{prefix} source provenance hash differs from captured text")
        if not isinstance(contract_version, str) or not contract_version.strip():
            raise ValueError(f"{prefix} has no contract version")
        if not isinstance(model_version, str) or not model_version.strip():
            raise ValueError(f"{prefix} has no model version")
        record_id, group_id = example.get("record_id"), example.get("group_id")
        if not all(isinstance(value, str) and value.strip() for value in (record_id, group_id)):
            raise ValueError(f"{prefix} has no record or group identity")

        user_prompt = (
            f"Create the required preprocessing result using only this source. "
            f"Contract: {contract_version}.\n\nSOURCE:\n{source_text}"
        )
        split = example["split"]
        messages = [
            {"role": "system", "content": "Return only the contract-compliant JSON result grounded in supplied source."},
            {"role": "user", "content": user_prompt},
        ]
        row = {
            "id": record_id,
            "group_id": group_id,
            "source_text": source_text,
            "source_sha256": digest,
            "contract_version": contract_version,
            "model_version": model_version,
            "provenance": _portable_provenance(provenance),
            "label_provenance": {
                "status": "teacher_verified",
                "confidence": confidence,
                "human_review": {
                    "reviewer": approval["reviewer"], "reason": approval["reason"],
                    "decision": approval.get("decision", "legacy_approved"),
                    "review_receipt": approval.get("review_receipt"),
                },
                "teacher": {
                    "model_id": model_id,
                    "revision": revision,
                    "validator_version": validator_version,
                    "verified_source_sha256": digest,
                    "evidence": evidence,
                },
            },
            "messages": messages,
        }
        if split == "train":
            messages.append({"role": "assistant", "content": ideal_output})
        else:
            row["expected"] = ideal_output
        result[split].append(row)
    if not result["train"] or not result["dev"] or not result["test"]:
        raise ValueError("approved pipeline manifest must contain train, dev, and test groups")
    return result


def write_preprocessing_sft_dataset(
    manifest: Mapping[str, Any], output_dir: str | Path, *, data_class: str,
) -> dict[str, dict[str, Any]]:
    """Write immutable splits and a pinned sidecar; require explicit data class."""
    validate_preprocessing_data_class(manifest, data_class)
    rows_by_split = export_preprocessing_sft_rows(manifest)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    encoded_by_split = {
        split: "".join(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n" for row in rows).encode("utf-8")
        for split, rows in rows_by_split.items()
    }
    receipts = {
        split: {
            "path": f"{split}.jsonl",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "rows": len(rows_by_split[split]),
        }
        for split, raw in encoded_by_split.items()
    }
    export_manifest = {
        "schema": "preprocessing_sft_export.v1",
        "data_class": data_class,
        "source_manifest_sha256": manifest["sha256"],
        "splits": receipts,
    }
    manifest_bytes = (json.dumps(export_manifest, ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    targets = {split: destination / receipt["path"] for split, receipt in receipts.items()}
    manifest_target = destination / "dataset-manifest.json"
    for split, raw in encoded_by_split.items():
        target = targets[split]
        if target.exists() and target.read_bytes() != raw:
            raise FileExistsError(f"refusing to overwrite different export file: {target.name}")
    if manifest_target.exists() and manifest_target.read_bytes() != manifest_bytes:
        raise FileExistsError("refusing to overwrite different dataset manifest")

    def create_once(target: Path, raw: bytes) -> None:
        if target.exists():
            return
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=destination)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temporary_name, target)
        except BaseException:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass
            raise
        else:
            os.unlink(temporary_name)

    for split, raw in encoded_by_split.items():
        create_once(targets[split], raw)
    create_once(manifest_target, manifest_bytes)
    return receipts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export approved local pipeline labels to preprocessing SFT JSONL")
    parser.add_argument("--manifest", required=True, type=Path, help="Approved ModelPipelineStore manifest JSON")
    parser.add_argument("--output-dir", required=True, type=Path, help="Local directory for immutable train/dev/test JSONL")
    parser.add_argument("--data-class", required=True,
                        choices=("synthetic-fixture", "operator-reviewed-local"),
                        help="Explicitly distinguish synthetic fixtures from reviewed local data")
    args = parser.parse_args(argv)
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        if not isinstance(manifest, Mapping):
            raise ValueError("pipeline manifest must be a JSON object")
        receipts = write_preprocessing_sft_dataset(manifest, args.output_dir, data_class=args.data_class)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(receipts, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
