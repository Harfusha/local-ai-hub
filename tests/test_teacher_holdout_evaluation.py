import hashlib
import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from file_card_fixture import CONTRACT, file_card_response
from local_ai_hub.training_teacher_worker import TeacherQueueWorker
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.teacher_adjudication import adjudicate_review
from tools.model_training.evaluate_teacher_holdout import evaluate_teacher_holdout


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def setup(tmp_path, grouped=False):
    database = tmp_path / "pipeline.sqlite3"
    store = ModelPipelineStore(database)
    worker = TeacherQueueWorker(store, "fixture-worker", lambda *_: {
        "ideal_output": {"selected": "a", "abstain": False},
        "label": {"selected": "a", "abstain": False}, "reason": "Synthetic fixture",
        "confidence": .8, "evidence": []}, model_id="fixture", model_revision="r1", admit=lambda _: True)
    for index in range(12):
        record = store.record({"task_types": ["decision"], "role": "fixture",
            "input": {"request": f"synthetic request {index}"}, "allowed_options": ["a", "b"],
            "contract_version": "v1", "group_id": f"group-{index // 2 if grouped else index}",
            "provenance": {"source": "synthetic-fixture"}}, capture_authorized=True)
        rid = record["record_id"]
        queued = store.enqueue_teacher(rid, "decision", capture_authorized=True)
        assert worker.run_one(queued["queue_id"])["status"] == "verified"
        review = prepare_review(store, queued["queue_id"], "fixture-reviewer", "r2")
        receipt = run_review(store, review, lambda _task, _prompt: {
            "ideal_output": {"selected": "a", "abstain": False},
            "label": {"selected": "a", "abstain": False}, "reason": "Independent synthetic review",
            "confidence": .8, "evidence": [],
        })
        assert receipt["status"] == "agreement"
        current_review = review_status(store, queued["queue_id"])[0]
        adjudicate_review(
            store, queued["queue_id"], "fixture-reviewer", "r2", review["primary_sha256"],
            expected_revision=current_review["revision"], decision="primary",
            reviewer="synthetic-reviewer", reason="Bound independent synthetic adjudication",
            human_confirmed=True,
        )
    manifest = store.build_manifest(task_type="decision")
    gold = [{"record_id": row["record_id"], "group_id": row["group_id"],
             "input_sha256": digest(row["sample"]["input"]), "independent_of_teacher": True,
             "reviewer": "synthetic-independent-fixture", "reviewed_at": "2026-01-01T00:00:00Z",
             "label": {"selected": "b", "abstain": False}}
            for row in manifest["examples"] if row["split"] == "test"]
    return database, manifest, gold


def test_independent_gold_measures_teacher_error_and_rejects_mismatches(tmp_path):
    database, manifest, gold = setup(tmp_path)
    result = evaluate_teacher_holdout(database, manifest, gold, teacher_model="fixture", teacher_revision="r1")
    assert result["counts"]["answered"] == len(gold)
    assert result["accuracy_all"] == 0
    assert result["group_evaluation"]["all_correct"] == 0
    assert result["group_evaluation"]["total"] == len({row["group_id"] for row in gold})
    assert result["calibration_sample_count"] == len(gold)
    assert result["expected_calibration_error_verified"] == pytest.approx(.8)
    assert result["answer_coverage"] == 1
    assert result["activation_eligible"] is False
    with pytest.raises(ValueError, match="identity"):
        evaluate_teacher_holdout(database, manifest, gold, teacher_model="fixture", teacher_revision="wrong")
    gold[0]["independent_of_teacher"] = False
    with pytest.raises(ValueError, match="attestation"):
        evaluate_teacher_holdout(database, manifest, gold, teacher_model="fixture", teacher_revision="r1")


def test_decision_safety_measures_false_acceptances_against_gold(tmp_path):
    database, manifest, gold = setup(tmp_path)
    for item in gold:
        item["label"] = {"selected": None, "abstain": True}
    result = evaluate_teacher_holdout(database, manifest, gold, teacher_model="fixture", teacher_revision="r1")
    safety = result["decision_safety"]
    assert safety["reference_abstentions"] == len(gold)
    assert safety["assessed_reference_abstentions"] == len(gold)
    assert safety["false_acceptances"] == len(gold)
    assert safety["false_acceptance_rate_assessed"] == 1
    assert safety["abstention_recall"] == 0
    groups = result["group_evaluation"]
    assert groups["negative_groups"] == groups["total"]
    assert groups["fully_assessed_negative_groups"] == groups["total"]
    assert groups["negative_groups_with_false_accept"] == groups["total"]
    assert groups["fully_assessed_negative_groups_with_false_accept"] == groups["total"]


def test_group_counts_do_not_treat_variants_as_independent(tmp_path):
    import sqlite3
    from contextlib import closing

    database, manifest, gold = setup(tmp_path, grouped=True)
    for row in gold:
        row["label"] = {"selected": "a", "abstain": False}
    before = evaluate_teacher_holdout(database, manifest, gold, teacher_model="fixture", teacher_revision="r1")
    assert before["group_evaluation"]["total"] < len(gold)
    assert before["group_evaluation"]["all_correct"] == before["group_evaluation"]["total"]
    with closing(sqlite3.connect(database)) as con:
        con.execute("UPDATE teacher_queue SET status='paused' WHERE record_id=?", (gold[0]["record_id"],))
        con.commit()
    after = evaluate_teacher_holdout(database, manifest, gold, teacher_model="fixture", teacher_revision="r1")
    assert after["group_evaluation"]["all_correct"] == before["group_evaluation"]["all_correct"] - 1
    assert after["counts"]["pending"] == 1
    for row in gold:
        row["label"] = {"selected": None, "abstain": True}
    negative = evaluate_teacher_holdout(database, manifest, gold, teacher_model="fixture", teacher_revision="r1")
    groups = negative["group_evaluation"]
    assert groups["fully_assessed_negative_groups"] == groups["negative_groups"] - 1
    assert groups["fully_assessed_negative_groups_with_false_accept"] == groups["fully_assessed_negative_groups"]


def test_holdout_requires_complete_gold_and_intact_manifest(tmp_path):
    database, manifest, gold = setup(tmp_path)
    with pytest.raises(ValueError, match="entire test"):
        evaluate_teacher_holdout(database, manifest, [], teacher_model="fixture", teacher_revision="r1")
    manifest["examples"][0]["group_id"] = "changed"
    with pytest.raises(ValueError, match="sealed"):
        evaluate_teacher_holdout(database, manifest, gold, teacher_model="fixture", teacher_revision="r1")


@pytest.mark.parametrize("task", ["embedding", "preprocessing"])
def test_other_roles_use_bound_inputs_and_independent_labels(tmp_path, task):
    database = tmp_path / "pipeline.sqlite3"
    store = ModelPipelineStore(database)

    def generate(_task, prompt):
        inputs = prompt["input"]
        if task == "embedding":
            label = {"positive_ids": [inputs["candidate_ids"][0]], "negative_ids": [inputs["candidate_ids"][1]]}
            evidence = []
        else:
            return {**file_card_response(inputs["source"]), "reason": "Synthetic fixture", "confidence": .9}
        return {"ideal_output": label, "label": label, "reason": "Synthetic fixture",
                "confidence": .9, "evidence": evidence}

    worker = TeacherQueueWorker(store, "fixture-worker", generate, model_id="fixture",
                                model_revision="r1", admit=lambda _: True)
    labels = {}
    # Independent documents are required by the fuzzy split guard.
    topics = ("astronomy", "bread baking", "network sockets", "ocean tides", "ceramic glazing",
              "forest ecology", "piano tuning", "railway signals", "algebra proofs", "bee colonies")
    distractors = ("volcano ash", "silver coins", "paper folding", "solar panels", "river erosion",
                   "bicycle brakes", "garden fences", "winter clothing", "copper wiring", "grain storage")
    for index in range(10):
        inputs = ({"query": topics[index], "candidate_ids": ["p", "n"],
                   "candidate_texts": [f"Research on {topics[index]}", f"Notes about {distractors[index]}"]} if task == "embedding"
                  else {"source": f"Alpha {index}"})
        record = store.record({"task_types": [task], "input": inputs, "contract_version": CONTRACT if task == "preprocessing" else "v1",
            "group_id": f"group-{index}", "provenance": {"source": "synthetic-fixture"}},
            capture_authorized=True)
        rid = record["record_id"]
        queue = store.enqueue_teacher(rid, task, capture_authorized=True)
        assert worker.run_one(queue["queue_id"])["status"] == "verified"
        review = prepare_review(store, queue["queue_id"], "fixture-reviewer", "r2")
        receipt = run_review(store, review, generate)
        assert receipt["status"] == "agreement"
        current_review = review_status(store, queue["queue_id"])[0]
        adjudicate_review(
            store, queue["queue_id"], "fixture-reviewer", "r2", review["primary_sha256"],
            expected_revision=current_review["revision"], decision="primary",
            reviewer="synthetic-reviewer", reason="Bound independent synthetic adjudication",
            human_confirmed=True,
        )
        labels[rid] = ({"positive_ids": ["p"], "negative_ids": ["n"]} if task == "embedding"
                       else file_card_response(inputs["source"])["label"])
    manifest = store.build_manifest(task_type=task)
    gold = [{"record_id": row["record_id"], "group_id": row["group_id"],
             "input_sha256": digest(row["sample"]["input"]), "independent_of_teacher": True,
             "reviewer": "fixture", "reviewed_at": "2026-01-01T00:00:00Z", "label": labels[row["record_id"]]}
            for row in manifest["examples"] if row["split"] == "test"]
    result = evaluate_teacher_holdout(database, manifest, gold, teacher_model="fixture", teacher_revision="r1")
    assert result["accuracy_all"] == 1
    assert result["confidence_bins"][0]["accuracy"] == 1


def test_holdout_rejects_abstention_bound_to_another_input(tmp_path):
    import sqlite3
    from contextlib import closing

    database, manifest, gold = setup(tmp_path)
    record_id = gold[0]["record_id"]
    with closing(sqlite3.connect(database)) as connection, connection:
        row = connection.execute(
            "SELECT proposal_json FROM teacher_queue WHERE record_id=? AND task='decision'", (record_id,)
        ).fetchone()
        proposal = json.loads(row[0])
        proposal["input"]["request"] = "different synthetic request"
        connection.execute(
            "UPDATE teacher_queue SET status='abstained', proposal_json=? WHERE record_id=? AND task='decision'",
            (json.dumps(proposal), record_id),
        )
    with pytest.raises(ValueError, match="teacher input identity mismatch"):
        evaluate_teacher_holdout(database, manifest, gold, teacher_model="fixture", teacher_revision="r1")

