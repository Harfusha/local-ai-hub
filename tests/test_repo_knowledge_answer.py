from copy import deepcopy

from local_ai_hub.repo_knowledge_answer import build_grounded_answer


def _item(record_id="paid", value=True):
    return {
        "revision": "a" * 64, "freshness": "matching_sources",
        "source_checks_complete": True,
        "record": {
            "kind": "business_rule", "id": record_id,
            "payload": {"title": "Paid orders", "statement": "Paid orders cannot change",
                        "layer": "intended", "claim_key": "paid.change", "claim_value": value},
            "provenance": {"origin_kind": "manual"},
            "evidence": [{"path": "order.py", "start_line": 1, "end_line": 2,
                          "content_digest": "b" * 64, "schema_version": 1}],
        },
    }


def test_answer_keeps_sources_and_separates_runtime_authority():
    item = _item()
    answer = build_grounded_answer([item], selection_complete=True)
    assert answer["statements"][0]["sources"] == item["record"]["evidence"]
    assert answer["statements"][0]["revision"] == item["revision"]
    assert answer["runtime_verified"] is False


def test_answer_omits_stale_incomplete_and_conflicting_records():
    stale = _item("stale")
    stale["freshness"] = "stale"
    partial = _item("partial")
    partial["source_checks_complete"] = False
    mismatch = _item("mismatch")
    mismatch["source_assertion"] = {"status": "mismatch"}
    answer = build_grounded_answer([_item(), _item("opposite", False), stale, partial, mismatch],
                                   selection_complete=False)
    assert answer["statements"] == []
    assert answer["conflicting_claim_keys"] == ["paid.change"]
    assert answer["omitted_record_count"] == 5
    assert answer["selection_complete"] is False


def test_answer_ignores_non_domain_records_and_uncited_records():
    other = deepcopy(_item())
    other["record"]["kind"] = "review"
    uncited = _item("uncited")
    uncited["record"]["evidence"] = []
    assert build_grounded_answer([other, uncited], selection_complete=True)["statements"] == []
