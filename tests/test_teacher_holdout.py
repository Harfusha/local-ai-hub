from copy import deepcopy
import json
import subprocess
import sys

import pytest

from local_ai_hub.teacher_holdout import evaluate_teacher_holdout, reference_sha256
from file_card_fixture import CONTRACT, file_card_response

TEACHER = {"model": "local-teacher", "revision": "r1"}


def row(task="decision"):
    reference = {
        "schema_version": 1, "example_id": "example-1", "task": task,
        "input": {"request": "find code", "options": ["a", "b"], "contract_version": "v1"},
        "raw_output": "a", "ideal_output": "a", "label": {"selected": "a", "abstain": False},
        "reason": "Synthetic fixture", "confidence": 0.8, "teacher": TEACHER.copy(), "evidence": [],
    }
    source = None
    if task == "embedding":
        reference["input"] = {"query": "find code", "candidate_ids": ["a", "b"],
                              "candidate_texts": ["alpha", "beta"], "contract_version": "v1"}
        reference["label"] = {"positive_ids": ["a"], "negative_ids": ["b"]}
    if task == "preprocessing":
        source = "class A {}"
        reference["input"] = {"source": source, "contract_version": CONTRACT}
        reference.update(file_card_response(source))
    return {"reference": reference, "prediction": deepcopy(reference), "source_text": source,
            "review": {"group_id": "holdout-1", "reviewer_id": "reviewer",
                       "status": "human_approved", "split": "holdout",
                       "reference_sha256": reference_sha256(reference)}}


@pytest.mark.parametrize("task", ["decision", "embedding", "preprocessing"])
def test_reviewed_holdout_scores_without_qualifying(task):
    report = evaluate_teacher_holdout([row(task)], teacher=TEACHER, training_groups={"train-1"})
    assert report["tasks"][task]["exact_accuracy"] == 1
    assert report["qualification"] == "not_assessed"
    assert "find code" not in json.dumps(report)
    assert len(report["holdout_sha256"]) == 64


def test_wrong_and_invalid_predictions_are_not_dropped():
    first = row()
    first["prediction"]["label"] = {"selected": "b", "abstain": False}
    second = row()
    second["reference"]["example_id"] = second["prediction"]["example_id"] = "example-2"
    second["review"]["reference_sha256"] = reference_sha256(second["reference"])
    second["prediction"]["confidence"] = "high"
    metrics = evaluate_teacher_holdout([first, second], teacher=TEACHER, training_groups=set())["tasks"]["decision"]
    assert metrics["total"] == 2 and metrics["valid"] == 1 and metrics["exact"] == 0


def test_reject_overlap_changed_reference_wrong_teacher_and_duplicates():
    original = row()
    with pytest.raises(ValueError):
        evaluate_teacher_holdout([original], teacher=TEACHER, training_groups={"holdout-1"})
    with pytest.raises(ValueError):
        evaluate_teacher_holdout([original, original], teacher=TEACHER, training_groups=set())
    changed = deepcopy(original)
    changed["reference"]["label"]["selected"] = "b"
    with pytest.raises(ValueError):
        evaluate_teacher_holdout([changed], teacher=TEACHER, training_groups=set())
    changed = deepcopy(original)
    changed["prediction"]["teacher"]["revision"] = "r2"
    with pytest.raises(ValueError):
        evaluate_teacher_holdout([changed], teacher=TEACHER, training_groups=set())


def test_cli_reads_local_bundle_and_emits_only_aggregate(tmp_path):
    bundle = tmp_path / "holdout.json"
    bundle.write_text(json.dumps({"teacher": TEACHER, "training_groups": [], "rows": [row()]}), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "local_ai_hub.teacher_holdout", str(bundle)],
                            capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["tasks"]["decision"]["exact_accuracy"] == 1
    assert "find code" not in result.stdout
