import json
from types import SimpleNamespace

from local_ai_hub.services import ServiceDelegationMixin


DIFF = ("--- a/divide.py\n+++ b/divide.py\n@@ -1,2 +1,2 @@\n"
        " def divide(a, b):\n-    return a / b if b else 0\n+    return a / b\n")


def test_review_rejects_disproved_syntax_claim_without_extra_inference():
    calls = []
    def delegate(payload):
        calls.append(payload)
        if len(calls) == 1:
            finding = {"title": "Syntax Error", "body": "Invalid syntax", "citation": {
                "path": "divide.py", "line": 2, "quote": "    return a / b"}}
            return {"success": True, "route": {"model": "fast"},
                    "text": json.dumps({"verdict": "fail", "findings": [finding]})}
        finding = {"title": "Zero divisor regression", "body": "Zero now raises ZeroDivisionError.",
                   "citation": {"path": "divide.py", "line": 2, "quote": "    return a / b"}}
        return {"success": True, "route": {"model": "reasoning"},
                "semantic_quality": {"usable": False, "bypass_reason": "unrelated_output"},
                "quality_warning": "unrelated_output", "bypass_reason": "unrelated_output",
                "text": json.dumps({"verdict": "fail", "findings": [finding]})}

    service = SimpleNamespace(delegate=delegate, router=SimpleNamespace(model_for_role=lambda _: "reasoning"))
    result = ServiceDelegationMixin.review(service, {"code": DIFF, "changed_paths": ["divide.py"]})
    assert len(calls) == 1
    assert result["review_consistency"]["usable"] is False
    assert result["semantic_quality"]["usable"] is False
    assert result["review_status"] == "requires_verification"


def test_review_keeps_explicit_model_selection():
    calls = []
    def delegate(payload):
        calls.append(payload)
        finding = {"title": "Syntax Error", "body": "Invalid syntax", "citation": {
            "path": "divide.py", "line": 2, "quote": "    return a / b"}}
        return {"success": True, "text": json.dumps({"verdict": "fail", "findings": [finding]})}

    service = SimpleNamespace(delegate=delegate, router=SimpleNamespace(model_for_role=lambda _: "reasoning"))
    result = ServiceDelegationMixin.review(service, {"code": DIFF, "changed_paths": ["divide.py"], "model": "fast"})
    assert len(calls) == 1
    assert result["review_consistency"]["usable"] is False
