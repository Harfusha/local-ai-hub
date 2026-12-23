import json
from types import SimpleNamespace

from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from local_ai_hub.semantic_quality import assess_review_consistency
from local_ai_hub.service_delegation import ServiceDelegationMixin


def test_excerpt_citations_are_verified_without_a_file_path():
    code = "def average(values):\n    return sum(values) / 0\n"
    finding = {"title": "Zero divisor", "body": "This raises a division error.",
               "citation": {"path": "input", "line": 2, "quote": "    return sum(values) / 0"}}
    report = json.dumps({"verdict": "fail", "findings": [finding]})
    assert assess_review_consistency(report, source_diff=code)["usable"]
    assert not assess_review_consistency('{"verdict":"pass","findings":[]}', source_diff=code)["usable"]
    finding["citation"]["quote"] = "invented"
    assert not assess_review_consistency(json.dumps({"verdict": "fail", "findings": [finding]}), source_diff=code)["usable"]


def test_review_does_not_retry_after_budget_exhaustion():
    calls = []
    budget = ExecutionBudget.from_request({}, {"execution_budget": {"max_model_calls": 1, "max_retries": 0}})

    def delegate(payload):
        calls.append(payload)
        budget.reserve("fast", 10, 10).complete(input_tokens=10, output_tokens=10)
        return {"success": True, "text": '{"verdict":"pass","findings":[]}'}

    service = SimpleNamespace(delegate=delegate, router=SimpleNamespace(model_for_role=lambda _: "reasoning"))
    with execution_budget_scope(budget):
        result = ServiceDelegationMixin.review(service, {
            "code": "--- a/f.py\n+++ b/f.py\n@@ -1 +1 @@\n-return 1\n+return x / 0\n"})
    assert len(calls) == 1
    assert result["review_status"] == "requires_verification"
