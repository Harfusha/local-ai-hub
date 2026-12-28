"""A large cited draft cannot consume the chance to use later small claims."""
import hashlib
from copy import deepcopy

from local_ai_hub.budget import estimate_tokens
from local_ai_hub.knowledge_chat_candidates import append_business_logic_context, draft_chat_statements


def _search(*order):
    sources = [{"id":f"E{i}","source":{"path":f"source{i}.py","content_digest":hashlib.sha256(str(i).encode()).hexdigest(),
                                      "start_line":1,"end_line":2}} for i in range(1,15)]
    claims = {
        "large":{"statement":"Review order constraints across all services.",
                 "evidence_ids":[f"E{i}" for i in range(1,13)]},
        "first":{"statement":"Paid orders can ship.","evidence_ids":["E13"]},
        "second":{"statement":"Late refunds require review.","evidence_ids":["E14"]},
    }
    return {"status":"available","match_mode":"relevant","page_scan_status":"complete",
            "matches":[{"business_logic":{"rules":[claims[key] for key in order],"evidence":sources}}]}


def _pack(result,budget,**kwargs):
    base={"success":True,"context":"Existing technical source context.","estimated_tokens":8}
    before=deepcopy(base)
    out=append_business_logic_context(base,result,budget,**kwargs)
    assert base==before
    return out


def _small_budget():
    return estimate_tokens(_pack(_search("first","second"),4096)["context"])


def test_large_first_does_not_hide_two_complete_short_claims():
    search=_search("large","first","second")
    unchanged=deepcopy(search)
    budget=_small_budget()
    out=_pack(search,budget)
    expected=_pack(_search("first","second"),budget)
    assert out["context"]==expected["context"]
    assert out["estimated_tokens"]==budget
    data=out["business_logic_context"]
    assert data["included_count"]==2 and data["omitted_count"]==1
    assert data["status"]=="budget_limited" and data["coverage_complete"] is False
    assert [row["statement"] for row in data["included"]]==["Paid orders can ship.","Late refunds require review."]
    assert all(len(row["sources"])==1 for row in data["included"])
    assert "Review order constraints" not in out["context"]
    assert search==unchanged


def test_large_middle_preserves_original_order_of_other_whole_claims():
    budget=_small_budget()
    out=_pack(_search("first","large","second"),budget)
    assert out["context"]==_pack(_search("first","second"),budget)["context"]
    assert out["business_logic_context"]["included_count"]==2
    assert out["business_logic_context"]["omitted_count"]==1


def test_large_claim_is_not_sliced_when_it_really_fits():
    out=_pack(_search("large","first","second"),4096)
    data=out["business_logic_context"]
    assert data["included_count"]==3 and data["omitted_count"]==0 and data["status"]=="available"
    assert len(data["included"][0]["sources"])==12
    assert out["estimated_tokens"]==estimate_tokens(out["context"])<=4096
    for i in range(1,13):
        assert f"source{i}.py:1-2 sha256=" in out["context"]


def test_existing_exact_review_dedup_excludes_only_same_short_claim():
    search=_search("large","first","second")
    second=draft_chat_statements(_search("second"),8)[0]
    review={"kind":second["kind"],"statement":second["statement"],"source_refs":second["sources"],
            "review_status":"reviewed_current"}
    out=_pack(search,_small_budget(),reviewed_records=[review])
    data=out["business_logic_context"]
    assert data["reviewed_duplicate_count"]==1 and data["included_count"]==1 and data["omitted_count"]==1
    assert "Paid orders can ship." in out["context"] and "Late refunds require review." not in out["context"]
    stale={**review,"review_status":"reviewed_needs_revalidation"}
    out=_pack(search,_small_budget(),reviewed_records=[stale])
    assert out["business_logic_context"]["included_count"]==2


def test_no_fit_leaves_technical_context_exact():
    for budget in (0,20):
        out=_pack(_search("large","first","second"),budget)
        assert out["context"]=="Existing technical source context."
        assert out["business_logic_context"]["status"]=="budget_limited"
        assert out["business_logic_context"]["included_count"]==0
        assert out["business_logic_context"]["omitted_count"]==3
