from __future__ import annotations

import hashlib

from local_ai_hub.model_pipeline import ModelPipelineStore


def _proposal(record_id: str, source: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "example_id": record_id,
        "task": "preprocessing",
        "input": {"source": source, "contract_version": "file-card-v1"},
        "raw_output": "malformed card",
        "ideal_output": '{"cards":[{"name":"Correct"}]}',
        "label": {"name": "Correct"},
        "reason": "Grounded in source definition.",
        "confidence": 0.96,
        "teacher": {"model": "local-teacher", "revision": "teacher-rev-1"},
        "evidence": [{"start": 0, "end": len(source), "quote": source}],
    }


def test_approved_preprocessing_manifest_keeps_raw_and_ideal_teacher_outputs(tmp_path) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    sources = (
        "class Alpha: alpha_value = 1; returns annotated section with data flow.",
        "def render_beta(records): joins archive rows and constructs ledger output.",
        "module Gamma stores token offsets; validation checks file ranges and labels.",
    )
    record_ids: list[str] = []
    for index, source in enumerate(sources):
        source_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()
        captured = store.record({
            "input": {"source": source},
            "result": {"raw_output": "malformed card"},
            "contract_version": "file-card-v1",
            "model_version": "candidate-v1",
            "provenance": {"source": "authorized-local-fixture", "source_sha256": source_hash},
            "group_id": f"project-{index}",
            "task_types": ["preprocessing"],
        }, capture_authorized=True)
        record_id = captured["record_id"]
        record_ids.append(record_id)
        queued = store.enqueue_teacher(record_id, "preprocessing", capture_authorized=True)
        claim = store.claim_teacher_job(queued["queue_id"], f"worker-{index}")
        result = store.submit_teacher_response(
            queued["queue_id"], f"worker-{index}", claim["revision"], _proposal(record_id, source),
        )
        assert result["status"] == "verified"
        store.transition(record_id, "approved", {
            "reviewer": "fixture-reviewer",
            "reason": "Verified corrected structure and source evidence.",
            "label": '{"name":"Correct"}',
        })

    manifest = store.build_manifest(task_type="preprocessing")

    assert len(manifest["examples"]) == 3
    for example in manifest["examples"]:
        teacher_event = next(event for event in example["events"] if event.get("teacher_verified") is True)
        assert teacher_event["raw_output"] == "malformed card"
        assert teacher_event["ideal_output"] == '{"cards":[{"name":"Correct"}]}'
        assert teacher_event["teacher"]["revision"] == "teacher-rev-1"
        assert teacher_event["validator_version"] == "teacher-validation-v1"
        assert teacher_event["created_at"] > 0
        assert teacher_event["evidence"]
        assert example["record_id"] in record_ids
