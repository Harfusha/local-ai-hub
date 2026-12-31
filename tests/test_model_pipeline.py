from __future__ import annotations

import hashlib
import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore


def _sample(index: int, *, task: str = "routing") -> dict:
    return {
        "task_types": [task],
        "input": {"request": f"request {index}"},
        "allowed_options": ["fast", "quality"],
        "contract_version": "routing.v1",
        "model_version": "baseline.v1",
        "group_id": f"project-{index}",
        "provenance": {"source": "authorized-local", "source_id": f"event-{index}"},
        "quality": {"status": "unreviewed"},
    }


def test_capture_requires_authorization_and_deduplicates_across_roles(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    sample = _sample(1)
    with pytest.raises(PermissionError):
        store.record(sample, capture_authorized=False)
    first = store.record(sample, capture_authorized=True)
    second = store.record({**sample, "task_types": ["retrieval"]}, capture_authorized=True)
    assert first["duplicate"] is False
    assert second["record_id"] == first["record_id"]
    assert second["duplicate"] is True


def test_manifest_contains_approved_evidence_and_group_holdout(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    for index in range(40):
        item = store.record(_sample(index), capture_authorized=True)
        store.transition(item["record_id"], "normalized", {"normalizer": "v1"})
        store.transition(item["record_id"], "candidate", {"teacher": "local-test-model", "label": "fast"})
        store.transition(item["record_id"], "approved", {"reviewer": "local-operator", "reason": "verified expected result", "label": "fast"})
    manifest = store.build_manifest(task_type="routing", dev_fraction=0.2, test_fraction=0.2)
    groups: dict[str, set[str]] = {}
    for row in manifest["examples"]:
        groups.setdefault(row["group_id"], set()).add(row["split"])
        assert row["events"][-1] == {"stage": "approved", "reviewer": "local-operator", "reason": "verified expected result", "label": "fast"}
    assert {row["split"] for row in manifest["examples"]} == {"train", "dev", "test"}
    assert all(len(splits) == 1 for splits in groups.values())
    unsigned = {key: value for key, value in manifest.items() if key != "sha256"}
    encoded = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert manifest["sha256"] == hashlib.sha256(encoded).hexdigest()


def test_manifest_keeps_exact_content_duplicates_in_one_split_across_groups(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    first_input = {"request": "same exact request"}
    for index in range(8):
        sample = _sample(index)
        if index == 1:
            sample["input"] = first_input
        else:
            sample["input"] = first_input if index == 0 else {"request": f"request {index}"}
        row = store.record(sample, capture_authorized=True)
        store.transition(row["record_id"], "normalized", {"normalizer": "v1"})
        store.transition(row["record_id"], "candidate", {"selection": "fixture"})
        store.transition(row["record_id"], "approved", {
            "reviewer": "fixture-reviewer", "reason": "split leakage fixture",
            "label": "fast" if index % 2 == 0 else "quality",
        })

    manifest = store.build_manifest(task_type="routing", dev_fraction=0.2, test_fraction=0.2)
    duplicate_splits = {
        row["split"] for row in manifest["examples"]
        if row["sample"]["input"] == first_input
    }
    assert len(duplicate_splits) == 1


def test_rejected_example_cannot_be_promoted_and_is_not_exported(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    row = store.record(_sample(1), capture_authorized=True)
    store.transition(row["record_id"], "rejected", {"reason": "source mismatch"})
    with pytest.raises(ValueError, match="invalid stage transition"):
        store.transition(row["record_id"], "approved", {"label": "fast"})
    with pytest.raises(ValueError, match="no approved examples"):
        store.build_manifest(task_type="routing")


def test_job_checkpoint_is_revision_gated_and_manifest_is_write_once(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    manifest_sha = "a" * 64
    assert store.save_job("job-1", {"kind": "decision", "seed": 7}, manifest_sha, "queued") == 1
    assert store.save_job("job-1", {"kind": "decision", "seed": 7}, manifest_sha, "running", {"epoch": 1}, expected_revision=1) == 2
    assert store.get_job("job-1")["checkpoint"] == {"epoch": 1}
    assert store.save_job("job-1", {"kind": "decision", "seed": 7}, manifest_sha, "paused", {"epoch": 2}, expected_revision=2) == 3
    with pytest.raises(ValueError, match="revision changed"):
        store.save_job("job-1", {"kind": "decision", "seed": 7}, manifest_sha, "running", expected_revision=2)
    target = tmp_path / "manifest.json"
    digest = store.write_manifest(target, {"schema_version": 1})
    assert digest == hashlib.sha256(target.read_bytes()).hexdigest()
    with pytest.raises(FileExistsError):
        store.write_manifest(target, {"schema_version": 1})


def test_job_resume_keeps_recipe_and_manifest_and_enforces_terminal_states(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    recipe = {"kind": "decision", "seed": 7}
    digest = "b" * 64
    assert store.save_job("job-2", recipe, digest, "queued") == 1
    with pytest.raises(ValueError, match="expected_revision"):
        store.save_job("job-2", recipe, digest, "running")
    assert store.save_job("job-2", recipe, digest, "running", expected_revision=1) == 2
    assert store.save_job("job-2", recipe, digest, "paused", {"epoch": 2}, expected_revision=2) == 3
    assert store.save_job("job-2", recipe, digest, "running", {"epoch": 2}, expected_revision=3) == 4
    with pytest.raises(ValueError, match="immutable"):
        store.save_job("job-2", {**recipe, "seed": 8}, digest, "paused", expected_revision=4)
    with pytest.raises(ValueError, match="immutable"):
        store.save_job("job-2", recipe, "c" * 64, "paused", expected_revision=4)
    assert store.save_job("job-2", recipe, digest, "complete", {"epoch": 4}, expected_revision=4) == 5
    with pytest.raises(ValueError, match="invalid job state transition"):
        store.save_job("job-2", recipe, digest, "running", expected_revision=5)


def test_approval_requires_human_evidence_and_split_fails_closed_for_tiny_data(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    row = store.record(_sample(1), capture_authorized=True)
    store.transition(row["record_id"], "normalized", {"normalizer": "v1"})
    store.transition(row["record_id"], "candidate", {"teacher": "local-model", "label": "fast"})
    with pytest.raises(ValueError, match="human reviewer, reason, and label"):
        store.transition(row["record_id"], "approved", {"label": "fast"})
    store.transition(row["record_id"], "approved", {"reviewer": "operator", "reason": "checked", "label": "fast"})
    with pytest.raises(ValueError, match="three independent groups"):
        store.build_manifest(task_type="routing")
