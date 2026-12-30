from __future__ import annotations

import pytest

from local_ai_hub.training_teacher import select_teacher_candidates


def _candidate(candidate_id: str, *, group: str | None = None, label: str = "route-a", **values):
    return {
        "candidate_id": candidate_id,
        "group_id": group or f"group-{candidate_id}",
        "task_type": "decision",
        "stage": "candidate",
        "authorized": True,
        "safe": True,
        "duplicate": False,
        "label_status": "pending",
        "predicted_label": label,
        **values,
    }


def test_selects_uncertain_abstained_corrected_and_disagreed_rows_first():
    rows = [
        _candidate("clear", confidence=0.99),
        _candidate("uncertain", confidence=0.1),
        _candidate("abstained", confidence=0.9, abstained=True),
        _candidate("corrected", confidence=0.99, user_corrected=True),
        _candidate("disagreed", confidence=0.99, disagreement_score=1.0),
    ]
    selected = select_teacher_candidates(rows, limit=3)
    assert selected == ("abstained", "uncertain", "disagreed")


def test_excludes_unauthorized_unsafe_duplicate_rejected_labeled_and_seen_ids():
    rows = [
        _candidate("ok", confidence=0.1),
        _candidate("unauthorized", confidence=0.0, authorized=False),
        _candidate("unsafe", confidence=0.0, safe=False),
        _candidate("duplicate", confidence=0.0, duplicate=True),
        _candidate("rejected", confidence=0.0, stage="rejected"),
        _candidate("labeled", confidence=0.0, label_status="approved"),
        _candidate("human-labeled", confidence=0.0, human_label="route-a"),
        _candidate("seen", confidence=0.0),
    ]
    assert select_teacher_candidates(rows, limit=20, already_labeled_ids={"seen"}) == ("ok",)


def test_duplicate_ids_are_excluded_and_class_and_group_limits_are_applied():
    rows = [
        _candidate("same-id", group="g1", label="a", confidence=0.0),
        _candidate("same-id", group="g2", label="b", confidence=0.0),
        _candidate("a1", group="g1", label="a", confidence=0.5),
        _candidate("a2", group="g2", label="a", confidence=0.5),
        _candidate("b1", group="g3", label="b", confidence=0.5),
    ]
    assert select_teacher_candidates(rows, limit=3) == ("a1", "b1", "a2")
    assert select_teacher_candidates(rows, limit=3, max_per_group=2) == ("a1", "b1", "a2")


def test_selection_is_stable_and_returns_only_candidate_ids():
    rows = [
        _candidate("z", label="x", confidence=0.5, private_text="do not return"),
        _candidate("a", label="y", confidence=0.5, private_text="do not return"),
    ]
    assert select_teacher_candidates(rows, limit=2) == ("a", "z")
    assert select_teacher_candidates(reversed(rows), limit=2) == ("a", "z")


@pytest.mark.parametrize("limit", [0, -1, 1001, True, 1.5])
def test_rejects_invalid_batch_limit(limit):
    with pytest.raises(ValueError, match="limit"):
        select_teacher_candidates([], limit=limit)


def test_skips_invalid_signals_without_failing_batch():
    rows = [
        _candidate("bad-confidence", confidence=float("nan")),
        _candidate("bad-disagreement", disagreement_score=2.0),
        _candidate("bad-flag", abstained=1),
        _candidate("valid", confidence=0.2),
    ]
    assert select_teacher_candidates(rows, limit=4) == ("valid",)
