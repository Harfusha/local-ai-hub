import json
from types import SimpleNamespace

from local_ai_hub.semantic_quality import assess_review_consistency
from local_ai_hub.services import ServiceDelegationMixin

DIFF = ("--- a/src/example.py\n+++ b/src/example.py\n@@ -1,2 +1,2 @@\n"
        " def divide(a, b):\n-    return a / b\n+    return a / (b - b)\n")


def report(line, quote):
    return json.dumps({"verdict": "fail", "findings": [{
        "title": "Zero divisor", "body": "The divisor becomes zero.",
        "citation": {"path": "src/example.py", "line": line, "quote": quote},
    }]})


def test_review_requires_changed_line_when_diff_has_additions():
    wrong = assess_review_consistency(report(1, "def divide(a, b):"), source_diff=DIFF)
    right = assess_review_consistency(report(2, "    return a / (b - b)"), source_diff=DIFF)
    assert wrong["reason"] == "invalid_citation"
    assert right["usable"] is True


def test_review_keeps_invalid_citation_output_and_removes_reasoning_trace():
    calls = []

    def delegate(payload):
        calls.append(payload)
        text = report(1, "def divide(a, b):") if len(calls) == 1 else report(2, "    return a / (b - b)")
        return {"success": True, "route": {"model": "fast" if len(calls) == 1 else "reasoning"},
                "text": text, "thinking": "unverified intermediate claims"}

    service = SimpleNamespace(delegate=delegate, router=SimpleNamespace(model_for_role=lambda _: "reasoning"))
    result = ServiceDelegationMixin.review(service, {"code": DIFF, "changed_paths": ["src/example.py"]})
    assert len(calls) == 1
    assert result["review_consistency"]["reason"] == "invalid_citation"
    assert result["semantic_quality"]["usable"] is False
    assert result["review_status"] == "requires_verification"
    assert result["success"] is True and result["text"]
    assert "thinking" not in result
    failed = calls[0]["format"]["anyOf"][1]
    citations = failed["properties"]["findings"]["items"]["properties"]["citation"]["anyOf"]
    assert len(citations) == 1
    assert citations[0]["properties"]["line"] == {"const": 2}


def test_deletion_only_diff_can_cite_remaining_context():
    diff = "--- a/src/example.py\n+++ b/src/example.py\n@@ -1,2 +1 @@\n keep = 1\n-remove = 2\n"
    assert assess_review_consistency(report(1, "keep = 1"), source_diff=diff)["usable"] is True

def test_false_pass_on_numeric_zero_divisor_is_not_usable():
    result = assess_review_consistency('{"verdict":"pass","findings":[]}', source_diff=DIFF)
    assert result["usable"] is False
    assert result["reason"] == "arithmetic_risk_requires_review"
    assert result["arithmetic_risk_locations"] == [{"path": "src/example.py", "line": 2}]


def test_review_does_not_flag_unrelated_subtraction():
    diff = "--- a/a.py\n+++ b/a.py\n@@ -0,0 +1 @@\n+result = a / (b - c)\n"
    result = assess_review_consistency('{"verdict":"pass","findings":[]}', source_diff=diff)
    assert result["usable"] is True


def test_false_pass_requires_verification_without_extra_inference():
    calls = []

    def delegate(payload):
        calls.append(payload)
        text = '{"verdict":"pass","findings":[]}' if len(calls) == 1 else report(2, "    return a / (b - b)")
        return {"success": True, "route": {"model": "fast" if len(calls) == 1 else "reasoning"}, "text": text}

    service = SimpleNamespace(delegate=delegate, router=SimpleNamespace(model_for_role=lambda _: "reasoning"))
    result = ServiceDelegationMixin.review(service, {"code": DIFF, "changed_paths": ["src/example.py"]})
    assert len(calls) == 1
    assert "possible zero divisors" in calls[0]["task"]
    assert result["review_consistency"]["reason"] == "arithmetic_risk_requires_review"
    assert result["semantic_quality"]["usable"] is False

def test_mcp_checks_review_when_backend_omits_quality():
    from local_ai_hub.mcp_task_context import _quality_check_semantic_result
    raw = {"success": True, "text": '{"verdict":"pass","findings":[]}'}
    result = _quality_check_semantic_result(raw, task="", context=DIFF,
        changed_paths=["src/example.py"], review_source=DIFF)
    assert result["review_status"] == "requires_verification"
    assert result["semantic_quality"]["usable"] is False
    assert result["review_consistency"]["reason"] == "arithmetic_risk_requires_review"


def test_mcp_preserves_backend_review_rejection():
    from local_ai_hub.mcp_task_context import _quality_check_semantic_result
    raw = {"success": True, "text": report(2, "    return a / (b - b)"),
           "semantic_quality": {"usable": False, "reason": "previous_rejection"}}
    result = _quality_check_semantic_result(raw, task="", context=DIFF,
        changed_paths=["src/example.py"], review_source=DIFF)
    assert result["review_status"] == "requires_verification"
    assert result["semantic_quality"]["usable"] is False

def test_blank_finding_fields_are_rejected():
    value = json.loads(report(2, "    return a / (b - b)"))
    value["findings"][0].update(title=" ", body=" ")
    result = assess_review_consistency(json.dumps(value), source_diff=DIFF)
    assert result["usable"] is False
    assert result["reason"] == "malformed_finding"
    assert result["malformed_finding_indices"] == [0]

def test_citation_only_body_is_rejected():
    value = json.loads(report(2, "    return a / (b - b)"))
    value["findings"][0]["body"] = "path: src/example.py, line: 2"
    result = assess_review_consistency(json.dumps(value), source_diff=DIFF)
    assert result["usable"] is False
    assert result["reason"] == "malformed_finding"
