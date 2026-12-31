"""Convert approved shared-pipeline examples to preprocessing SFT rows."""

from __future__ import annotations

import hashlib
from typing import Any, Mapping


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
        sample = example.get("sample")
        input_value = sample.get("input") if isinstance(sample, Mapping) else None
        source_text = input_value.get("source") if isinstance(input_value, Mapping) else None
        if not isinstance(source_text, str) or not source_text:
            raise ValueError(f"{prefix} has no exact source text")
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
        model_version = sample.get("model_version")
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
            "provenance": dict(provenance),
            "label_provenance": {
                "status": "teacher_verified",
                "confidence": confidence,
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
