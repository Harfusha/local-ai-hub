from __future__ import annotations

import hashlib
import pytest
from file_card_fixture import CONTRACT, file_card_response

from local_ai_hub.model_pipeline import ModelPipelineStore


def _proposal(record_id: str, source: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "example_id": record_id,
        "task": "preprocessing",
        "input": {"source": source, "contract_version": CONTRACT},
        "raw_output": "malformed card",
        **file_card_response(source),
        "reason": "Grounded in source definition.",
        "confidence": 0.96,
        "teacher": {"model": "local-teacher", "revision": "teacher-rev-1"},
    }


def test_teacher_outputs_cannot_be_approved_without_bound_human_review(tmp_path) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    sources = (
        "class Alpha: alpha_value = 1; returns annotated section with data flow.",
        "def render_beta(records): joins archive rows and constructs ledger output.",
        "module Gamma stores token offsets; validation checks file ranges and labels.",
    )
    for index, source in enumerate(sources):
        source_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()
        captured = store.record({
            "input": {"source": source},
            "result": {"raw_output": "malformed card"},
            "contract_version": CONTRACT,
            "model_version": "candidate-v1",
            "provenance": {"source": "authorized-local-fixture", "source_sha256": source_hash},
            "group_id": f"project-{index}",
            "task_types": ["preprocessing"],
        }, capture_authorized=True)
        record_id = captured["record_id"]
        queued = store.enqueue_teacher(record_id, "preprocessing", capture_authorized=True)
        claim = store.claim_teacher_job(queued["queue_id"], f"worker-{index}")
        result = store.submit_teacher_response(
            queued["queue_id"], f"worker-{index}", claim["revision"], _proposal(record_id, source),
        )
        assert result["status"] == "verified"
        with pytest.raises(ValueError, match="bound human adjudication"):
            store.transition(record_id, "approved", {
                "reviewer": "fixture-reviewer",
                "reason": "Verified corrected structure and source evidence.",
                "label": '{"name":"Correct"}',
            })
        example = store.get_record(record_id, retrieval_authorized=True)
        assert example["stage"] == "candidate"
        teacher_event = next(event for event in example["events"] if event.get("teacher_verified") is True)
        assert teacher_event["raw_output"] == "malformed card"
        assert teacher_event["ideal_output"] == file_card_response(source)["ideal_output"]
        assert teacher_event["teacher"]["revision"] == "teacher-rev-1"
        assert teacher_event["validator_version"] == "teacher-validation-v1"
        assert teacher_event["created_at"] > 0
        assert teacher_event["evidence"]

    with pytest.raises(ValueError, match="no approved examples"):
        store.build_manifest(task_type="preprocessing")
