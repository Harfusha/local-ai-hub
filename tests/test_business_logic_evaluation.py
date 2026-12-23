import pytest

from local_ai_hub.business_logic_evaluation import score_business_logic_cases


def case(identity, language, gold, predictions, matches):
    return {"case_id": identity, "language": language, "label_reviewed": True, "mapping_reviewed": True,
            "gold_ids": gold, "prediction_ids": predictions,
            "matches": [{"gold_id": g, "prediction_id": p} for g, p in matches]}


def test_scoring_preserves_language_no_match_and_unreviewed_cases():
    rows = [case("en-1", "en", ["g1", "g2"], ["p1", "p2"], [("g1", "p1")]),
            case("cs-1", "cs", [], [], []), case("cs-2", "cs", [], ["p3"], []),
            {"case_id": "pending", "language": "cs", "label_reviewed": False}]
    result = score_business_logic_cases(rows)
    assert result["status"] == "partial" and result["unscored_cases"] == 1
    assert result["overall"]["precision"] == pytest.approx(1 / 3)
    assert result["overall"]["recall"] == 0.5
    assert result["by_language"]["cs"]["correct_no_match"] == 1
    assert result["by_language"]["cs"]["recall"] is None


def test_duplicate_semantic_mapping_is_rejected():
    with pytest.raises(ValueError, match="one-to-one"):
        score_business_logic_cases([case("a", "en", ["g"], ["p1", "p2"], [("g", "p1"), ("g", "p2")])])
