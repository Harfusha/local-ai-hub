import pytest

from tools.model_training.select_review import select


def test_review_prioritizes_errors_and_balances_roles_without_group_repeats():
    def row(id, group, role, quality, feedback=None, stage="raw"):
        return {"record_id": id, "group_id": group, "task_types": [role], "stage": stage,
                "sample": {"quality": quality, "feedback": feedback}}

    records = [row("a", "g1", "decision", {}),
               row("b", "g2", "decision", {"confidence": .2, "disagreement": True}),
               row("c", "g2", "embedding", {"error": True}),
               row("d", "g3", "embedding", {}, {"corrected": True}),
               row("e", "g4", "decision", {}, stage="approved")]
    selected = select(records, 3)
    assert [item["record_id"] for item in selected] == ["b", "d", "a"]
    assert selected[0]["reasons"] == ["low_confidence", "disagreement"]
    with pytest.raises(ValueError):
        select(records, 0)


def test_review_uses_teacher_proposal_confidence():
    records = [{"record_id": "a", "group_id": "a", "task_types": ["embedding"],
                "stage": "candidate", "sample": {}, "proposal": {"confidence": .3}},
               {"record_id": "b", "group_id": "b", "task_types": ["embedding"],
                "stage": "raw", "sample": {}}]
    assert select(records, 1) == [{"record_id": "a", "role": "embedding", "reasons": ["low_confidence"]}]
