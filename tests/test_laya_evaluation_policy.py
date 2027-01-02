import pytest

from local_ai_hub.laya_evaluation_policy import assess_evaluation_policy, validate_evaluation_policy


def paired_row(**fields):
    return {"target": "a", "laya": "a", "baseline": "a", **fields}


def test_required_language_must_have_independent_paired_results():
    policy = validate_evaluation_policy({
        "min_test_groups": 1, "min_pair_coverage": 0.9, "min_accuracy_delta": 0,
        "required_languages": ["en", "cs"],
    })
    coverage = {"next_step": {"en": {
        "test_rows": 1, "paired_rows": 1, "laya_accuracy": 1.0, "deterministic_accuracy": 1.0,
        "paired_correctness": {"both_correct": 1, "laya_only_correct": 0,
                               "baseline_only_correct": 0, "neither_correct": 0},
    }}}
    rows = {"next_step": [paired_row(language="en", group_id="repo-a", runtime_identity={"model": "a"})]}
    report = assess_evaluation_policy(policy, coverage, rows)
    assert report["status"] == "THRESHOLDS_NOT_MET"
    assert report["groups"]["next_step"]["cs"]["reasons"] == ["missing_required_language"]
    coverage["next_step"]["cs"] = dict(coverage["next_step"]["en"])
    rows["next_step"].append(paired_row(language="cs", group_id="repo-b", runtime_identity={"model": "a"}))
    assert assess_evaluation_policy(policy, coverage, rows)["status"] == "THRESHOLDS_MET"


@pytest.mark.parametrize("languages", [[], ["en", "en"], ["und"], ["CS"], ["en", 3], ["../../cs"]])
def test_required_languages_must_be_unique_canonical_tags(languages):
    with pytest.raises(ValueError, match="required_languages"):
        validate_evaluation_policy({
            "min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
            "required_languages": languages,
        })


@pytest.mark.parametrize("categories", [[], ["next_step", "next_step"], ["unknown"], ["NEXT_STEP"], ["next_step", 1]])
def test_required_categories_must_be_unique_supported_values(categories):
    with pytest.raises(ValueError, match="required_categories"):
        validate_evaluation_policy({
            "min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
            "required_categories": categories,
        })


def test_required_category_without_test_rows_cannot_pass():
    policy = validate_evaluation_policy({
        "min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
        "required_categories": ["next_step", "delegation"],
    })
    metric = {"test_rows": 1, "paired_rows": 1, "laya_accuracy": 1.0, "deterministic_accuracy": 1.0,
              "paired_correctness": {"both_correct": 1, "laya_only_correct": 0,
                                     "baseline_only_correct": 0, "neither_correct": 0}}
    row = paired_row(language="en", group_id="group-a", runtime_identity={"model": "a"})
    coverage, rows = {"next_step": {"en": metric}}, {"next_step": [row]}
    report = assess_evaluation_policy(policy, coverage, rows)
    assert report["status"] == "THRESHOLDS_NOT_MET"
    assert report["missing_required_categories"] == ["delegation"]
    coverage["delegation"] = {"en": metric}
    rows["delegation"] = [row]
    report = assess_evaluation_policy(policy, coverage, rows)
    assert report["status"] == "THRESHOLDS_MET"
    assert report["category_scope"] == "declared_and_observed"
    assert report["missing_required_categories"] == []


def test_zero_test_rows_fail_closed_without_division_error():
    policy = validate_evaluation_policy({
        "min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
        "required_categories": ["next_step"],
    })
    coverage = {"next_step": {"en": {
        "test_rows": 0, "paired_rows": 0, "laya_accuracy": 0.0, "deterministic_accuracy": 0.0,
    }}}
    row = {"language": "en", "group_id": "g1", "runtime_identity": {"model": "a"}}
    report = assess_evaluation_policy(policy, coverage, {"next_step": [row]})
    assert report["status"] == "THRESHOLDS_NOT_MET"
    assert "pair_coverage_below_threshold" in report["groups"]["next_step"]["en"]["reasons"]


def test_undeclared_categories_are_explicitly_observed_only():
    policy = validate_evaluation_policy({
        "min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
    })
    assert assess_evaluation_policy(policy, {}, {})["category_scope"] == "observed_only"


def test_promotion_review_requires_verified_runtime_and_declared_categories():
    policy = validate_evaluation_policy({
        "min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
        "required_categories": ["next_step"], "required_languages": ["en"],
    })
    coverage = {"next_step": {"en": {
        "test_rows": 1, "paired_rows": 1, "laya_accuracy": 1.0, "deterministic_accuracy": 1.0,
        "paired_correctness": {"both_correct": 1, "laya_only_correct": 0,
                               "baseline_only_correct": 0, "neither_correct": 0},
    }}}
    row = paired_row(language="en", group_id="g1", split_name="test",
                     runtime_identity={"execution_verification": "NOT_VERIFIED"})
    report = assess_evaluation_policy(policy, coverage, {"next_step": [row]})
    assert report["status"] == "THRESHOLDS_MET"
    assert report["promotion_review"] == {"status": "NOT_READY", "reasons": ["runtime_execution_not_verified"]}
    row["runtime_identity"]["execution_verification"] = "VERIFIED"
    report = assess_evaluation_policy(policy, coverage, {"next_step": [row]})
    assert report["promotion_review"] == {"status": "REVIEW_REQUIRED", "reasons": []}
    for split in (None, "train", "calibration"):
        row["split_name"] = split
        report = assess_evaluation_policy(policy, coverage, {"next_step": [row]})
        assert report["promotion_review"] == {"status": "NOT_READY", "reasons": ["held_out_test_unverified"]}
    row["split_name"] = "test"
    del policy["required_categories"]
    report = assess_evaluation_policy(policy, coverage, {"next_step": [row]})
    assert report["promotion_review"]["reasons"] == ["required_categories_not_predeclared"]
    policy["required_categories"] = ["next_step"]
    del policy["required_languages"]
    report = assess_evaluation_policy(policy, coverage, {"next_step": [row]})
    assert report["status"] == "THRESHOLDS_MET"
    assert report["promotion_review"] == {
        "status": "NOT_READY", "reasons": ["required_languages_not_predeclared"],
    }


def test_accuracy_threshold_accepts_exact_paired_count_boundary():
    policy = validate_evaluation_policy({
        "min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0.1,
    })
    metric = {"test_rows": 10, "paired_rows": 10, "laya_accuracy": 0.6,
              "deterministic_accuracy": 0.5,
              "paired_correctness": {"both_correct": 5, "laya_only_correct": 1,
                                     "baseline_only_correct": 0, "neither_correct": 4}}
    rows = {"next_step": [paired_row(language="en", group_id=f"g{i}", runtime_identity={"model": "a"},
                                     baseline="b" if i == 0 or i >= 6 else "a", laya="a" if i < 6 else "b")
                          for i in range(10)]}
    result = assess_evaluation_policy(policy, {"next_step": {"en": metric}}, rows)
    assert result["status"] == "THRESHOLDS_MET"
    assert result["groups"]["next_step"]["en"]["accuracy_delta"] == 0.1


@pytest.mark.parametrize("paired,total,correct", [(10, 10, 10), (1, 1, 10), (1, 0, 1), (True, 1, 1)])
def test_claimed_counts_cannot_replace_observed_test_pairs(paired, total, correct):
    policy = {"min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
              "required_languages": ["en"], "required_categories": ["next_step"]}
    metric = {"test_rows": total, "paired_rows": paired,
              "paired_correctness": {"both_correct": correct, "laya_only_correct": 0,
                                     "baseline_only_correct": 0, "neither_correct": 0}}
    row = {"language": "en", "group_id": "g1", "split_name": "test",
           "runtime_identity": {"execution_verification": "VERIFIED"}}
    result = assess_evaluation_policy(policy, {"next_step": {"en": metric}}, {"next_step": [row]})
    assert result["status"] == "THRESHOLDS_NOT_MET"
    assert result["promotion_review"]["status"] == "NOT_READY"


def test_counts_disagreeing_with_paired_predictions_cannot_qualify():
    policy = validate_evaluation_policy({
        "min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
        "required_languages": ["en"], "required_categories": ["next_step"],
    })
    metric = {"test_rows": 1, "paired_rows": 1,
              "paired_correctness": {"both_correct": 1, "laya_only_correct": 0,
                                     "baseline_only_correct": 0, "neither_correct": 0}}
    row = paired_row(language="en", group_id="g1", split_name="test",
                     baseline="b", runtime_identity={"execution_verification": "VERIFIED"})
    report = assess_evaluation_policy(policy, {"next_step": {"en": metric}}, {"next_step": [row]})
    assert report["status"] == "THRESHOLDS_NOT_MET"
    assert "paired_count_mismatch" in report["groups"]["next_step"]["en"]["reasons"]
    assert report["promotion_review"]["status"] == "NOT_READY"


def test_accuracy_without_observed_pair_counts_cannot_qualify_for_review():
    policy = validate_evaluation_policy({
        "min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
        "required_languages": ["en"], "required_categories": ["next_step"],
    })
    metric = {"test_rows": 1, "paired_rows": 1, "laya_accuracy": 1.0, "deterministic_accuracy": 0.0}
    row = {"language": "en", "group_id": "g1", "split_name": "test",
           "runtime_identity": {"execution_verification": "VERIFIED"}}
    report = assess_evaluation_policy(policy, {"next_step": {"en": metric}}, {"next_step": [row]})
    assert report["status"] == "THRESHOLDS_NOT_MET"
    assert "paired_count_mismatch" in report["groups"]["next_step"]["en"]["reasons"]
    assert report["promotion_review"]["status"] == "NOT_READY"


@pytest.mark.parametrize("missing", ["language", "group_id", "runtime_identity"])
def test_malformed_evidence_rows_fail_closed_and_keep_valid_rows(missing):
    policy = validate_evaluation_policy({
        "min_test_groups": 1, "min_pair_coverage": 0.5, "min_accuracy_delta": 0,
        "required_languages": ["en"], "required_categories": ["next_step"],
    })
    metric = {
        "test_rows": 2, "paired_rows": 1,
        "paired_correctness": {
            "both_correct": 1, "laya_only_correct": 0,
            "baseline_only_correct": 0, "neither_correct": 0,
        },
    }
    valid = paired_row(
        language="en", group_id="g1", split_name="test",
        runtime_identity={"execution_verification": "VERIFIED"},
    )
    malformed = dict(valid)
    malformed.pop(missing)
    report = assess_evaluation_policy(
        policy, {"next_step": {"en": metric}}, {"next_step": [valid, malformed]},
    )

    assert report["status"] == "THRESHOLDS_NOT_MET"
    assert report["groups"]["next_step"]["en"]["accuracy_delta"] == 0.0
    assert "malformed_evaluation_evidence" in report["groups"]["next_step"]["en"]["reasons"]
    assert report["promotion_review"]["status"] == "NOT_READY"
    assert "malformed_evaluation_evidence" in report["promotion_review"]["reasons"]
