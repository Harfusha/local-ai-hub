import json

import pytest


@pytest.mark.parametrize("source,fix", [
    ('def seconds(ms):\n    """Convert milliseconds to seconds."""\n    return ms * 1000',
     'ms / 1000'),
    ('def sale(price, pct):\n    """Subtract percentage discount."""\n    return price * (1 + pct / 100)',
     'price * (1 - pct / 100)'),
    ('def sorted_copy(xs):\n    """Return a sorted copy without changing values."""\n    return xs.sort()',
     'sorted(xs)'),
    ('def first_n(xs, n):\n    """Return at most the first n entries."""\n    return xs[:n+1]',
     'xs[:n]'),
])
def test_python_review_detects_documented_behavior_mismatch(source, fix):
    from local_ai_hub.semantic_quality import python_review_counterexamples

    original = source.splitlines()[-1].strip().removeprefix("return ")
    assert python_review_counterexamples(source)
    assert not python_review_counterexamples(source.replace(original, fix))

from local_ai_hub.semantic_quality import assess_review_consistency


@pytest.mark.parametrize(("line", "body", "supported"), [
    ("review = None", "The review classified the response as 'equ' but it should be equivalent.", False),
    ("elif not any(issues.values()):", "For some categories ('uncertain') there are no associated values.", False),
    ("return review.get('ok')", "The review accepts the string 'false' as a truthy flag.", True),
    ("result = None", "Input 'x' returns None instead of the expected integer.", True),
    ("return x / y", "Division fails when y is zero.", True),
])
def test_review_checks_claim_beyond_exact_quote(line, body, supported):
    report = {"verdict": "fail", "findings": [{
        "title": "Incorrect validation", "body": body,
        "citation": {"path": "input", "line": 1, "quote": line},
    }]}
    quality = assess_review_consistency(json.dumps(report), source_diff=line)
    assert quality["usable"] is supported
    assert quality["semantic_truth_verified"] is False
    if not supported:
        assert quality["reason"] == "field_claim_requires_verification"
        assert quality["unsupported_field_claim_indices"] == [0]


@pytest.mark.parametrize(("body", "supported"), [
    ("The local reviewer did not return valid JSON data.", False),
    ("Input: <JSON> Actual: <result> Expected: <required result>", False),
    ("Input: {} Actual: rejects missing input Expected: rejects missing input.", False),
    ("Input: [] Expected: reject this object Actual: accepts", False),
    ("a a 0e6258c-134-4b9d-bd74-2a6a7e68b3b", False),
    ("Input: [] Actual: returns a list Expected: reject a non-object", True),
])
def test_json_validation_review_needs_a_trace(body, supported):
    source = "value = json.loads(text)\nif value is None:\n    raise ValueError()\nreturn value"
    report = {"verdict": "fail", "findings": [{
        "title": "Invalid JSON input accepted", "body": body,
        "citation": {"path": "input", "line": 2, "quote": "if value is None:"},
    }]}
    quality = assess_review_consistency(json.dumps(report), source_diff=source)
    assert quality["usable"] is supported


def test_anonymous_python_excerpt_is_parsed_before_accepting_syntax_claim():
    source = "def parse_flag(text):\n    return bool(text)"
    report = {"verdict": "fail", "findings": [{
        "title": "Syntax error", "body": "The file contains syntax errors.",
        "citation": {"path": "input", "line": 1, "quote": "def parse_flag(text):"},
    }]}
    quality = assess_review_consistency(json.dumps(report), source_diff=source)
    assert not quality["usable"]
    assert quality["reason"] == "syntax_claim_unverified"


def test_small_validator_review_has_guard_evidence_and_respects_overrides():
    from local_ai_hub.services import LocalAIServices
    service = object.__new__(LocalAIServices)
    calls = []

    def delegate(payload):
        calls.append(payload)
        return {"success": True, "text": '{"verdict":"pass","findings":[]}'}

    service.delegate = delegate
    code = "x = json.loads(text)\nif x is None:\n    raise ValueError()\nflag = bool(x)"
    request = {"model": "qwen2.5-coder:3b", "code": code}
    service.review(request)
    assert calls[0]["context"] == code
    assert calls[0]["temperature"] == 0
    assert "L2 enters raise branch" in calls[0]["task"]
    assert "L4 check whether" in calls[0]["task"]
    service.review({**request, "temperature": 0.1, "format": "text"})
    assert calls[1]["temperature"] == 0.1
    assert calls[1]["format"] == "text"
    assert "L2 enters raise branch" not in calls[1]["task"]


def test_json_counterexample_blocks_a_false_pass_without_executing_code():
    from local_ai_hub.services import LocalAIServices
    from local_ai_hub.semantic_quality import json_boolean_evidence
    service = object.__new__(LocalAIServices)
    service.delegate = lambda _: {"success": True, "text": '{"verdict":"pass","findings":[]}'}
    code = (
        "def decode(raw):\n"
        "    import json\n"
        "    flag = json.loads(raw)\n"
        "    if flag is None:\n"
        "        raise ValueError('boolean required')\n"
        "    return bool(flag)"
    )
    result = service.review({"model": "qwen2.5-coder:3b", "code": code})
    assert result["review_status"] == "requires_verification"
    assert result["static_findings"][0]["citation"]["line"] == 6
    assert result["semantic_quality"]["usable"] is False
    assert not json_boolean_evidence(code.replace("flag is None", "type(flag) is not bool"))
    assert not json_boolean_evidence(code.replace("return bool(flag)", "return flag"))
    assert not json_boolean_evidence(code.replace("boolean required", "null unsupported"))
    assert not json_boolean_evidence("bool = custom\n" + code)
    import json
    trace = {"guard": "not isinstance(flag, bool)"}

    def trace_model(payload):
        assert "JSON string accepted" not in payload["task"]
        assert "verdict" not in payload["format"]["properties"]
        return {"success": True, "text": json.dumps(trace)}

    service.delegate = trace_model
    result = service.review({"model": "qwen2.5-coder:3b", "code": code})
    assert result["model_repair"] == trace
    assert result["review_status"] == "usable_advisory", result
    assert json.loads(result["text"])["verdict"] == "fail"
    trace["guard"] = "unchanged"
    result = service.review({"model": "qwen2.5-coder:3b", "code": code})
    assert result["review_status"] == "requires_verification"
    assert "model_repair" not in result


@pytest.mark.parametrize("snippet,bad,fix", [
    ("def fetch(xs, pos):\n    if pos <= len(xs):\n        return xs[pos]", "<=", "<"),
    ('def mean(xs):\n    """Return zero for empty input."""\n    return sum(xs)/len(xs)',
     "len(xs)", "len(xs) if xs else 0"),
    ("def add(x, acc=[]):\n    acc.append(x)\n    return acc", "acc=[]", "acc"),
    ("def inside(n):\n    return n >= 1 or n <= 9", " or ", " and "),
    ('def limit(n):\n    """Use 5 only for None."""\n    return n or 5',
     "n or 5", "5 if n is None else n"),
])
def test_small_review_checks_concrete_counterexamples_without_forging_model_output(snippet, bad, fix):
    from local_ai_hub.services import LocalAIServices
    service = object.__new__(LocalAIServices)
    original = '{"verdict":"pass","findings":[]}'
    service.delegate = lambda _: {"success": True, "text": original}
    request = {"model": "qwen2.5-coder:3b", "code": snippet}
    result = service.review(request)
    assert result["review_status"] == "requires_verification"
    assert result["text"] == original
    citation = result["static_findings"][0]["citation"]
    assert snippet.splitlines()[citation["line"] - 1] == citation["quote"]
    for override in ({"code": snippet.replace(bad, fix)}, {"format": "text"}, {"model": "other:7b"}):
        assert "static_findings" not in service.review({**request, **override})
