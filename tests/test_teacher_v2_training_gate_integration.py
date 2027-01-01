"""Simulated operator review only. No real data, teacher, model or training.

The simulated local provenance exercises the real admission branch in a temporary
database. It is not evidence of actual operator review or production eligibility.
"""

import hashlib
import itertools
import json
from types import SimpleNamespace

import pytest

from local_ai_hub import model_pipeline, teacher_adjudication
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.training_teacher_worker import TeacherQueueWorker
from tools.model_training.evaluate_teacher_holdout import evaluate_teacher_training_admission
from tools.model_training.shared_training_service import _require_teacher_quality


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def write_json(path, value):
    path.write_bytes(encoded(value))
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def simulated_review(tmp_path, monkeypatch):
    # One deterministic clock keeps forward-available split boundaries reproducible.
    ticks = itertools.count(1000)
    clock = SimpleNamespace(time=lambda: next(ticks))
    monkeypatch.setattr(model_pipeline, "time", clock)
    monkeypatch.setattr(teacher_adjudication, "time", clock)
    database = tmp_path / "simulated.sqlite3"
    store = ModelPipelineStore(database)

    def generate(_task, payload):
        negative = "negative" in payload["input"]["request"]
        label = {"selected": None if negative else "a", "abstain": negative}
        return {"ideal_output": label, "label": label, "reason": "Simulated fixture",
                "confidence": .8, "evidence": []}

    worker = TeacherQueueWorker(store, "simulated-worker", generate, model_id="simulated-teacher",
                                model_revision="fixture-r1", admit=lambda _: True)
    for start, stop in ((0, 36), (36, 48), (48, 60)):
        batch = []
        for index in range(start, stop):
            # Source is deliberately simulated local provenance for this test only.
            request = f"{'cs' if index % 2 else 'en'} {'negative' if index % 4 < 2 else 'positive'} {index}"
            record = store.record({"task_types": ["decision"], "role": "fixture", "input": {"request": request},
                "allowed_options": ["a", "b"], "contract_version": "v1", "group_id": f"fixture-{index}",
                "provenance": {"source": "local-operator-fixture"}},
                capture_authorized=True)
            queued = store.enqueue_teacher(record["record_id"], "decision", capture_authorized=True)
            batch.append((request, queued))
        for request, queued in batch:
            assert worker.run_one(queued["queue_id"])["status"] == "verified"
            review = prepare_review(store, queued["queue_id"], "simulated-reviewer", "fixture-r2")
            secondary = {**generate("decision", {"input": {"request": request}}),
                         "teacher": {"model": "simulated-reviewer", "revision": "fixture-r2"}}
            assert run_review(store, review, lambda _task, _prompt: secondary)["status"] == "agreement"
            revision = review_status(store, queued["queue_id"])[0]["revision"]
            approved = adjudicate_review(
                store, queued["queue_id"], "simulated-reviewer", "fixture-r2", review["primary_sha256"],
                expected_revision=revision, decision="primary", reviewer="simulated-reviewer",
                reason="synthetic fixture only", human_confirmed=True,
            )
            assert approved["stage"] == "approved"
    manifest = store.build_manifest(task_type="decision", dev_fraction=0.2, test_fraction=0.2,
                                    split_policy="forward_available_v1")
    gold = []
    for row in manifest["examples"]:
        if row["split"] != "test":
            continue
        request = row["sample"]["input"]["request"]
        negative = "negative" in request
        gold.append({"record_id": row["record_id"], "group_id": row["group_id"],
                     "input_sha256": digest(row["sample"]["input"]), "language": request[:2],
                     "independent_of_teacher": True, "reviewer": "simulated-independent-reviewer",
                     "reviewed_at": "2026-01-01T00:00:00Z",
                     "label": {"selected": None if negative else "a", "abstain": negative}})
    rule = {"min_groups": 1, "min_group_accuracy": 1.0, "min_answer_coverage": .25,
            "min_negative_groups": 1, "max_false_acceptance": 0.0}
    policy = {"schema": "teacher-training-policy-v2", "task": "decision", "manifest_task_type": "decision",
              "teacher": {"model": "simulated-teacher", "revision": "fixture-r1"},
              "manifest_sha256": manifest["sha256"], "gold_sha256": digest(gold),
              "data_class": "operator-reviewed-local", "min_groups": 1, "min_accuracy": 1.0,
              "min_answer_coverage": .25, "min_negative_groups": 1, "max_false_acceptance": 0.0,
              "language_rules": {"cs": dict(rule), "en": dict(rule)}}
    assessment = evaluate_teacher_training_admission(database, manifest, gold, teacher_model="simulated-teacher",
                                                     teacher_revision="fixture-r1", policy=policy)
    assert assessment["status"] == "review_required"
    assert assessment["training_authorized"] is False
    assert assessment["activation_eligible"] is False
    quality = {"database_path": str(database), "gold_path": str(tmp_path / "gold.json"),
               "policy_path": str(tmp_path / "policy.json"), "review_path": str(tmp_path / "review.json"),
               "teacher_model": "simulated-teacher", "teacher_revision": "fixture-r1",
               "evaluation_sha256": digest(assessment["evaluation"])}
    quality["gold_sha256"] = write_json(tmp_path / "gold.json", gold)
    quality["policy_sha256"] = write_json(tmp_path / "policy.json", policy)
    review = {"schema": "teacher-training-review-v1", "decision": "approved", "task": "decision",
              "manifest_sha256": manifest["sha256"], "gold_sha256": quality["gold_sha256"],
              "policy_sha256": quality["policy_sha256"], "evaluation_sha256": quality["evaluation_sha256"],
              "teacher": policy["teacher"], "reviewer": "simulated-operator",
              "reviewed_at": "2026-01-01T00:00:00Z"}
    quality["review_sha256"] = write_json(tmp_path / "review.json", review)
    return manifest, {"training": {"data_class": "operator-reviewed-local", "teacher_quality": quality}}, policy, gold, assessment


def test_real_policy_rejects_explicitly_simulated_source(simulated_review):
    from copy import deepcopy
    from pathlib import Path

    manifest, envelope, policy, gold, _ = simulated_review
    marked = deepcopy(manifest)
    marked["examples"][0]["sample"]["provenance"]["simulated"] = True
    database = Path(envelope["training"]["teacher_quality"]["database_path"])
    with pytest.raises(ValueError, match="data class differs"):
        evaluate_teacher_training_admission(database, marked, gold, teacher_model="simulated-teacher",
                                            teacher_revision="fixture-r1", policy=policy)


def test_real_gate_accepts_exact_simulated_review(simulated_review):
    manifest, envelope, _, _, assessment = simulated_review
    identity = _require_teacher_quality(envelope, manifest, task="decision")
    assert identity["evaluation_sha256"] == digest(assessment["evaluation"])
    assert set(assessment["evaluation"]["by_language_groups"]) >= {"cs", "en"}


def test_real_gate_rejects_tampered_review(simulated_review):
    manifest, envelope, _, _, _ = simulated_review
    quality = envelope["training"]["teacher_quality"]
    from pathlib import Path

    Path(quality["review_path"]).write_text('{}', encoding="utf-8")
    with pytest.raises(ValueError):
        _require_teacher_quality(envelope, manifest, task="decision")


def test_real_gate_rejects_missing_language_even_with_rebound_policy(simulated_review):
    manifest, envelope, policy, gold, _ = simulated_review
    from pathlib import Path

    quality = envelope["training"]["teacher_quality"]
    for row in gold:
        row["language"] = "en"
    quality["gold_sha256"] = write_json(Path(quality["gold_path"]), gold)
    policy["gold_sha256"] = quality["gold_sha256"]
    quality["policy_sha256"] = write_json(Path(quality["policy_path"]), policy)
    with pytest.raises(ValueError, match="assessment rejected"):
        _require_teacher_quality(envelope, manifest, task="decision")
