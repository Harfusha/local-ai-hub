import hashlib
from file_card_fixture import CONTRACT, file_card_response
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.teacher_review_service import schedule_teacher_review
from local_ai_hub.training_teacher_worker import TeacherQueueWorker


def fixture(tmp_path, suffix="", primary_revision="r1"):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    source = "class Alpha: source defines Alpha." + suffix
    record = store.record({
        "input": {"source": source}, "result": {"raw_output": "private original"},
        "contract_version": CONTRACT, "model_version": "base",
        "provenance": {"source": "fixture", "source_sha256": hashlib.sha256(source.encode()).hexdigest()},
        "group_id": "fixture-alpha" + suffix, "task_types": ["preprocessing"],
    }, capture_authorized=True)
    queue = store.enqueue_teacher(record["record_id"], "preprocessing", capture_authorized=True)

    def generate(_task, _prompt):
        return {**file_card_response(source), "reason": "Source names Alpha.", "confidence": .9}

    worker = TeacherQueueWorker(store, "fixture-worker", generate, model_id="primary",
                                model_revision=primary_revision, admit=lambda _: True)
    assert worker.run_one(queue["queue_id"])["status"] == "verified"
    return store, queue["queue_id"], record["record_id"], generate


def test_same_artifact_under_different_tag_is_not_independent(tmp_path):
    store, qid, _, _ = fixture(tmp_path, primary_revision="a" * 64)
    with pytest.raises(ValueError, match="distinct"):
        prepare_review(store, qid, "different-tag", "sha256:" + "a" * 64)
    assert review_status(store, qid) == []


def test_blind_review_is_durable_idempotent_and_deleted_with_record(tmp_path):
    store, qid, rid, generate = fixture(tmp_path)
    assert review_status(store, qid) == []
    with pytest.raises(ValueError, match="distinct"):
        prepare_review(store, qid, "PRIMARY", "r2")
    handle = prepare_review(store, qid, "secondary", "r2")
    seen = []

    def blind(task, prompt):
        seen.append(prompt)
        assert "raw_output" not in prompt and "label" not in prompt
        assert "private original" not in repr(prompt)
        return generate(task, prompt)

    assert run_review(store, handle, blind)["status"] == "agreement"
    assert run_review(store, handle, blind)["status"] == "agreement"
    assert len(seen) == 1
    status = review_status(store, qid)
    assert status[0]["receipt"]["human_approved"] is False
    assert "private original" not in repr(status)
    assert store.delete_record(rid, deletion_authorized=True)
    assert review_status(store, qid) == []


def test_disagreement_and_invalid_results_are_not_approval(tmp_path):
    store, qid, _, generate = fixture(tmp_path)
    handle = prepare_review(store, qid, "secondary", "r2")

    def disagree(task, prompt):
        proposal = generate(task, prompt)
        proposal.update(file_card_response(proposal["label"]["evidence"][0]["quote"], "Defines Alpha."))
        return proposal

    assert run_review(store, handle, disagree)["status"] == "disagreement"
    handle = prepare_review(store, qid, "third", "r3")
    assert run_review(store, handle, lambda *_: {"confidence": float("nan")})["status"] == "invalid"
    assert {row["status"] for row in review_status(store, qid)} == {"disagreement", "invalid"}


def test_human_adjudication_binds_exact_review_and_selected_proposal(tmp_path):
    from local_ai_hub.teacher_adjudication import adjudicate_review, review_detail

    store, qid, rid, generate = fixture(tmp_path)
    handle = prepare_review(store, qid, "secondary", "r2")

    def disagree(task, prompt):
        proposal = generate(task, prompt)
        proposal.update(file_card_response(proposal["label"]["evidence"][0]["quote"], "Defines Alpha."))
        return proposal

    assert run_review(store, handle, disagree)["status"] == "disagreement"
    key = (qid, "secondary", "r2", handle["primary_sha256"])
    with pytest.raises(PermissionError):
        review_detail(store, *key)
    detail = review_detail(store, *key, retrieval_authorized=True)
    kwargs = {"expected_revision": detail["revision"], "decision": "secondary",
              "reviewer": "fixture-human", "reason": "Checked source."}
    with pytest.raises(PermissionError):
        adjudicate_review(store, *key, **kwargs)
    with pytest.raises(ValueError):
        adjudicate_review(store, *key, **{**kwargs, "expected_revision": 1}, human_confirmed=True)
    result = adjudicate_review(store, *key, **kwargs, human_confirmed=True)
    assert result["stage"] == "approved"
    record = store.get_record(rid, retrieval_authorized=True)
    event = record["events"][-1]
    assert event["stage"] == "approved"
    assert event["approved_proposal"]["label"]["purpose"] == "Defines Alpha."
    from tools.model_training.pipeline_export import export_preprocessing_sft_rows

    example = {"record_id": rid, "group_id": record["group_id"], "split": "train",
               "sample": record["sample"], "events": record["events"]}
    examples = [example]
    for split in ("dev", "test"):
        other_store, other_qid, other_rid, other_generate = fixture(tmp_path / split, split)
        other_handle = prepare_review(other_store, other_qid, "secondary", "r2")
        run_review(other_store, other_handle, other_generate)
        revision = review_status(other_store, other_qid)[0]["revision"]
        adjudicate_review(other_store, other_qid, "secondary", "r2", other_handle["primary_sha256"],
                          expected_revision=revision, decision="primary", reviewer="fixture-human",
                          reason="Source checked.", human_confirmed=True)
        other_record = other_store.get_record(other_rid, retrieval_authorized=True)
        examples.append({"record_id": other_rid, "group_id": other_record["group_id"], "split": split,
                         "sample": other_record["sample"], "events": other_record["events"]})
    exported = export_preprocessing_sft_rows({"task_type": "preprocessing", "examples": examples})
    row = exported["train"][0]
    assert row["messages"][-1]["content"] == event["approved_proposal"]["ideal_output"]
    assert row["label_provenance"]["teacher"]["model_id"] == "secondary"
    with pytest.raises(ValueError):
        adjudicate_review(store, *key, **kwargs, human_confirmed=True)


def test_failed_review_can_resume_without_repeating_completed_work(tmp_path):
    store, qid, _, generate = fixture(tmp_path)
    handle = prepare_review(store, qid, "secondary", "r2")

    def fail(*_args):
        raise RuntimeError("local runtime unavailable")

    with pytest.raises(RuntimeError):
        run_review(store, handle, fail)
    assert review_status(store, qid)[0]["status"] == "queued"
    assert run_review(store, handle, generate)["status"] == "agreement"


def test_http_review_status_and_schedule_are_distinct(monkeypatch):
    from local_ai_hub import http_api_post, teacher_review_service

    app, calls, responses = object(), [], []
    monkeypatch.setattr(http_api_post, "services_module", SimpleNamespace(APP=app))
    monkeypatch.setattr(teacher_review_service, "get_teacher_review_status",
                        lambda actual, qid: calls.append(("status", actual, qid)) or {"success": True})
    monkeypatch.setattr(teacher_review_service, "schedule_teacher_review",
                        lambda actual, qid: calls.append(("schedule", actual, qid)) or {"success": True})
    handler = http_api_post.HttpPostHelpersMixin()
    handler._send = lambda code, body: responses.append((code, body))
    for action, expected in (("review_status", 200), ("schedule_review", 202)):
        handler._handle_post_model_training_teacher_run({"action": action, "queue_id": "a" * 32})
        assert responses[-1][0] == expected
    assert [call[0] for call in calls] == ["status", "schedule"]
    handler._handle_post_model_training_teacher_run({"action": "schedule_review", "queue_ids": []})
    assert responses[-1][0] == 400


def test_scheduler_admits_separate_reviewer_and_deduplicates(tmp_path, monkeypatch):
    import json

    store, qid, _, generate = fixture(tmp_path)
    calls = []
    chats = []

    def chat(model, *, messages, **_kwargs):
        prompt = json.loads(messages[-1]["content"])
        chats.append((model, prompt))
        assert "raw_output" not in prompt
        source = prompt["input"]["source"]
        return {"message": {"content": json.dumps(generate("preprocessing", {"source": source}))}}

    def enqueue(model, **kwargs):
        job = SimpleNamespace(id=len(calls), done=threading.Event())
        calls.append((model, kwargs, job))
        return job

    app = SimpleNamespace(model_pipeline=store, scheduler=SimpleNamespace(enqueue=enqueue),
                          runtime=SimpleNamespace(chat=chat, model_digest=lambda model, **kwargs: "b" * 64),
                          config={"training_capture": {"teacher": {"enabled": True, "review": {
                              "enabled": True, "model": "secondary", "revision": "b" * 64}}}})
    try:
        assert schedule_teacher_review(app, qid)["status"] == "scheduled"
        assert schedule_teacher_review(app, qid)["status"] == "scheduled"
        assert len(calls) == 1 and calls[0][0] == "secondary"
        assert calls[0][1]["background"] is True and calls[0][1]["priority"] == 0
        assert calls[0][1]["execute"]()["status"] == "agreement"
        assert chats[0][0] == "secondary"
        assert schedule_teacher_review(app, qid)["status"] == "agreement"
        app.config = {}
        with pytest.raises(PermissionError):
            schedule_teacher_review(app, qid)
    finally:
        for _, _, job in calls:
            job.done.set()


def test_review_recovers_expired_lease_after_store_reopen(tmp_path):
    import sqlite3
    import time

    store, qid, _, generate = fixture(tmp_path)
    handle = prepare_review(store, qid, "secondary", "r2")
    db = sqlite3.connect(store.path)
    try:
        db.execute(
            """UPDATE teacher_reviews SET status='running', revision=revision+1,
               lease_expires=? WHERE queue_id=? AND reviewer_model=?
               AND reviewer_revision=? AND primary_sha256=?""",
            (time.time() - 1, qid, handle["model"], handle["model_revision"],
             handle["primary_sha256"]),
        )
        db.commit()
    finally:
        db.close()

    reopened = ModelPipelineStore(store.path)
    assert review_status(reopened, qid)[0]["status"] == "running"
    receipt = run_review(reopened, handle, generate)

    assert receipt["status"] == "agreement"
    assert review_status(reopened, qid)[0]["status"] == "agreement"
    assert run_review(reopened, handle, lambda *_: pytest.fail("completed review reran")) == receipt
