from __future__ import annotations

import hashlib
import json

import pytest
from file_card_fixture import CONTRACT, file_card_response


def _seal(manifest):
    manifest["schema_version"] = 1
    manifest.pop("sha256", None)
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    manifest["sha256"] = hashlib.sha256(raw).hexdigest()
    return manifest


def _refresh_review_hash(example):
    from local_ai_hub.teacher_independent_review import _digest

    approval = example["events"][1]
    digest = _digest(approval["approved_proposal"])
    approval["review_receipt"]["proposal_sha256"] = [digest, digest]

from tools.model_training.pipeline_export import (
    export_preprocessing_sft_rows,
    write_preprocessing_sft_dataset,
)
from tools.model_training.manifest import validate_dataset_pair


def _example(record_id: str, split: str, source: str) -> dict[str, object]:
    response = file_card_response(source)
    proposal = {
        "schema_version": 1,
        "example_id": record_id,
        "task": "preprocessing",
        "input": {"source": source, "contract_version": CONTRACT},
        "raw_output": "synthetic raw output",
        "ideal_output": response["ideal_output"],
        "label": response["label"],
        "reason": "Synthetic source checked.",
        "confidence": 0.94,
        "teacher": {"model": "local-teacher", "revision": "teacher-r1"},
        "evidence": response.get("evidence", []),
    }
    from local_ai_hub.teacher_independent_review import _digest

    proposal_digest = _digest(proposal)
    return {
        "record_id": record_id,
        "group_id": f"group-{record_id}",
        "split": split,
        "sample": {
            "input": {"source": source, "contract_version": CONTRACT},
            "contract_version": CONTRACT,
            "model_version": "preprocessor-v1",
            "provenance": {
                "source": "synthetic-fixture",
                "evidence_class": "synthetic-fixture",
                "source_path": "C:\\Private\\example\\source.py",
                "repository_root": "C:\\Private\\example",
                "capture_location": "C:/Private/example/source.py",
            },
        },
        "events": [
            {
                "stage": "candidate",
                "task": "preprocessing",
                "proposal_schema_version": 1,
                "input": {"source": source, "contract_version": CONTRACT},
                "raw_output": "synthetic raw output",
                "reason": "Synthetic source checked.",
                "teacher_verified": True,
                "validator_version": "teacher-validation-v1",
                "teacher": {"model": "local-teacher", "revision": "teacher-r1"},
                "confidence": 0.94,
                **response,
            },
            {"stage": "approved", "reviewer": "fixture-reviewer", "reason": "Source checked.",
             "label": response["ideal_output"], "decision": "primary", "human_approved": True,
             "approved_proposal": proposal,
             "review_receipt": {"status": "agreement", "proposal_sha256": [proposal_digest, proposal_digest]}},
        ],
    }


def test_preprocessing_export_rejects_legacy_approval_without_bound_teacher_review():
    example = _example("rec", "train", "Source contains the approved card fields.")
    approval = example["events"][1]
    for key in ("decision", "human_approved", "approved_proposal", "review_receipt"):
        approval.pop(key, None)
    with pytest.raises(ValueError, match="approved proposal lacks human review receipt"):
        export_preprocessing_sft_rows({"task_type": "preprocessing", "examples": [example]})


@pytest.mark.parametrize("change", ["contract", "source", "schema", "output"])
def test_preprocessing_export_revalidates_teacher_proposal(change):
    example = _example("rec", "train", "Source contains the approved card fields.")
    proposal = example["events"][1]["approved_proposal"]
    if change == "contract":
        proposal["input"]["contract_version"] = "different"
    elif change == "source":
        proposal["input"]["source"] = "Different source."
    elif change == "schema":
        proposal["schema_version"] = 2
    else:
        proposal["ideal_output"] = '{"name":"different"}'
    _refresh_review_hash(example)
    with pytest.raises(ValueError, match="approved proposal is not bound to verified review"):
        export_preprocessing_sft_rows({"task_type": "preprocessing", "examples": [example]})


@pytest.mark.parametrize("task", ["embedding", "decision", None])
def test_preprocessing_export_rejects_other_or_missing_teacher_task(task):
    example = _example("rec", "train", "Source contains the approved card fields.")
    proposal = example["events"][1]["approved_proposal"]
    if task is None:
        del proposal["task"]
    else:
        proposal["task"] = task
    _refresh_review_hash(example)
    with pytest.raises(ValueError, match="approved proposal is not bound to verified review"):
        export_preprocessing_sft_rows({"task_type": "preprocessing", "examples": [example]})


def test_file_card_normalization_reconstructs_exact_bytes():
    import hashlib
    from tools.model_training.pipeline_export import _source_matches_original

    raw = b"first\r\nsecond\nthird\rfourth"
    digest = hashlib.sha256(raw).hexdigest()
    text = "first\nsecond\nthird\nfourth"
    assert _source_matches_original(text, digest, "CLR")
    assert not _source_matches_original(text.replace("second", "changed"), digest, "CLR")
    assert not _source_matches_original(text, digest, "LCR")
    assert not _source_matches_original(text, digest, None)
    assert not _source_matches_original(text, "a" * 64, None)


def test_file_card_capture_provenance_preserves_original_byte_hash():
    import hashlib

    examples = []
    for split in ("train", "dev", "test"):
        source = f"class {split}:\n    pass\n"
        example = _example("rec-" + split, split, source)
        sample = example["sample"]
        del sample["model_version"]
        raw_hash = hashlib.sha256(source.replace("\n", "\r\n").encode()).hexdigest()
        sample["provenance"] = {"source": "preprocess_file_card", "source_sha256": raw_hash,
                                "model_version": "local-preprocessor-r1"}
        examples.append(example)
    rows = export_preprocessing_sft_rows({"task_type": "preprocessing", "examples": examples})
    row = rows["train"][0]
    assert row["model_version"] == "local-preprocessor-r1"
    assert row["provenance"]["original_source_sha256"] != row["source_sha256"]
    assert row["provenance"]["source_sha256"] == row["source_sha256"]
    assert row["provenance"]["source_normalization"] == "utf8_newlines_lf_v1"


def test_export_preserves_three_group_splits_and_passes_sft_validation(tmp_path) -> None:
    sources = [
        "class Alpha: source establishes alpha card fields and validation.",
        "def beta(records): source describes beta fields and record mapping.",
        "module Gamma stores gamma fields; parser validates offsets and ranges.",
    ]
    manifest = {
        "task_type": "preprocessing",
        "examples": [
            _example("rec-a", "train", sources[0]),
            _example("rec-b", "dev", sources[1]),
            _example("rec-c", "test", sources[2]),
        ],
    }

    exported = export_preprocessing_sft_rows(manifest)

    assert [len(exported[split]) for split in ("train", "dev", "test")] == [1, 1, 1]
    provenance = exported["train"][0]["provenance"]
    assert provenance["source"] == "synthetic-fixture"
    assert not {"source_path", "repository_root", "capture_location"} & set(provenance)
    assert "C:\\Private" not in json.dumps(provenance)
    train_path, test_path = tmp_path / "train.jsonl", tmp_path / "test.jsonl"

    train_path.write_text(json.dumps(exported["train"][0]) + "\n", encoding="utf-8")
    test_path.write_text(json.dumps(exported["test"][0]) + "\n", encoding="utf-8")
    checked = validate_dataset_pair(
        train_path, test_path, task_type="preprocessing_sft",
        output_schema={"type": "object", "required": ["purpose"], "properties": {"purpose": {"type": "string"}}},
    )
    assert checked["train_rows"] == checked["evaluation_rows"] == 1


def test_export_rejects_unapproved_candidate() -> None:
    example = _example("rec-a", "train", "class Alpha has grounded fields.")
    example["events"] = example["events"][:1]
    with pytest.raises(ValueError, match="not human approved"):
        export_preprocessing_sft_rows({"task_type": "preprocessing", "examples": [example]})


def test_export_does_not_accept_fabricated_evidence() -> None:
    example = _example("rec-a", "train", "class Alpha has grounded fields.")
    example["events"][1]["approved_proposal"]["evidence"][0]["quote"] = "different text"
    _refresh_review_hash(example)
    manifest = {"task_type": "preprocessing", "examples": [example]}
    with pytest.raises(ValueError, match="approved proposal is not bound to verified review"):
        export_preprocessing_sft_rows(manifest)


def test_write_export_is_idempotent_and_refuses_different_overwrite(tmp_path) -> None:
    manifest = {
        "task_type": "preprocessing",
        "examples": [
            _example("rec-a", "train", "class Alpha has grounded fields."),
            _example("rec-b", "dev", "function Beta maps records into output."),
            _example("rec-c", "test", "module Gamma validates content offsets."),
        ],
    }
    _seal(manifest)
    output = tmp_path / "private-dataset"

    with pytest.raises(ValueError, match="synthetic data cannot be reclassified"):
        write_preprocessing_sft_dataset(manifest, output, data_class="operator-reviewed-local")
    assert not output.exists()

    receipts = write_preprocessing_sft_dataset(manifest, output, data_class="synthetic-fixture")
    repeated = write_preprocessing_sft_dataset(manifest, output, data_class="synthetic-fixture")

    assert receipts == repeated
    assert all(receipts[split]["path"] == f"{split}.jsonl" for split in ("train", "dev", "test"))
    assert all(receipts[split]["rows"] == 1 for split in ("train", "dev", "test"))
    sidecar = json.loads((output / "dataset-manifest.json").read_text(encoding="utf-8"))
    assert sidecar["schema"] == "preprocessing_sft_export.v1"
    assert sidecar["data_class"] == "synthetic-fixture"
    assert sidecar["source_manifest_sha256"] == manifest["sha256"]
    assert sidecar["splits"] == receipts
    (output / "train.jsonl").write_text("different\n", encoding="utf-8")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        write_preprocessing_sft_dataset(manifest, output, data_class="synthetic-fixture")
