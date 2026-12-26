from types import SimpleNamespace

import pytest

from local_ai_hub.service_code_assist import generate_tests


@pytest.mark.parametrize("flags", [
    {"complete": False},
    {"final_response_produced": False},
    {"final_response_status": "incomplete"},
    {"stop_reason": "length"},
    {"outcome_unknown": True},
])
def test_generated_tests_do_not_promote_incomplete_code(flags):
    def generate(*args, **kwargs):
        return {"success": True, "text": "def test_example():\n    assert True\n", **flags}

    service = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, _generate=generate)
    result = generate_tests(service, {"code": "def example(): return True", "framework": "pytest"})
    assert result["success"] is False
    assert result["complete"] is False
    assert "test_code" not in result


def test_generated_tests_accept_completed_discoverable_code():
    service = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, _generate=lambda *a, **k: {
        "success": True, "text": "def test_example():\n    assert True\n",
    })
    result = generate_tests(service, {"code": "def example(): return True", "framework": "pytest"})
    assert result["success"] is True
    assert "def test_example" in result["test_code"]


@pytest.mark.parametrize("flags", [
    {"complete": False}, {"final_response_produced": False},
    {"final_response_status": "incomplete"}, {"stop_reason": "length"},
])
def test_code_insertion_does_not_promote_incomplete_output(flags):
    from local_ai_hub.service_code_assist import complete_code

    service = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, _generate=lambda *a, **k: {
        "success": True, "text": "return 42", **flags,
    })
    result = complete_code(service, {"prefix": "def example():\n"})
    assert result["success"] is False
    assert "completion" not in result


def _diff_generated(text):
    service = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, _generate=lambda *a, **k: {
        "success": True, "text": text,
    })
    return generate_tests(service, {"code": "+def example(): return True"}, diff_context=True)


def test_diff_generation_keeps_all_same_language_blocks():
    fence = chr(96) * 3
    result = _diff_generated(
        f"{fence}python\ndef test_first():\n    assert True\n{fence}\n"
        f"{fence}py\ndef test_second():\n    assert 2 == 2\n{fence}"
    )
    assert result["success"] is True
    assert "def test_first" in result["test_code"]
    assert "def test_second" in result["test_code"]


def test_diff_generation_preserves_mixed_language_blocks():
    fence = chr(96) * 3
    text = (f"{fence}python\ndef test_a(): assert True\n{fence}\n"
            f"{fence}js\ntest('a', () => {{}})\n{fence}")
    result = _diff_generated(text)
    assert result["success"] is True
    assert result["test_code_format"] == "fenced_multiple_languages"
    assert f"{fence}python" in result["test_code"]
    assert f"{fence}javascript" in result["test_code"]
    service = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, _generate=lambda *a, **k: {
        "success": True, "text": text,
    })
    single = generate_tests(service, {"code": "def example(): return True", "framework": "pytest"})
    assert single["success"] is False
    assert single["error_code"] == "model_output_mixed_test_blocks"


def test_diff_generation_rejects_empty_language_in_mixed_blocks():
    fence = chr(96) * 3
    result = _diff_generated(f"{fence}python\ndef test_a(): assert True\n{fence}\n"
                             f"{fence}js\n// no tests\n{fence}")
    assert result["success"] is False
    assert result["error_code"] == "model_output_no_tests"


@pytest.mark.parametrize("text", ["Here are the tests.", "pass", "def helper(): return 1"])
def test_diff_generation_does_not_accept_prose_or_helpers_as_tests(text):
    result = _diff_generated(text)
    assert result["success"] is False
    assert result["error_code"] == "model_output_no_tests"


def test_diff_generation_rejects_invalid_unfenced_python():
    result = _diff_generated("def test_broken(:\n    assert True")
    assert result["success"] is False
    assert result["error_code"] == "model_output_invalid_python"


def test_diff_service_returns_mixed_blocks_with_format():
    from local_ai_hub.service_code_assist import generate_tests_for_diff

    fence = chr(96) * 3
    text = (f"{fence}python\ndef test_a(): assert True\n{fence}\n"
            f"{fence}javascript\ntest('a', () => {{}})\n{fence}")
    service = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, deterministic=None,
                              _generate=lambda *a, **k: {"success": True, "text": text})
    result = generate_tests_for_diff(service, ".", diff="+changed")
    assert result["success"] is True
    assert result["test_code_format"] == "fenced_multiple_languages"
    assert result["test_skeleton"] == text.replace(f"{fence}\n{fence}", f"{fence}\n\n{fence}")
    assert result["requires_review"] is True
    assert result["validated"] is False

def test_implicit_code_tasks_use_primary_before_legacy_fast():
    from local_ai_hub.service_code_assist import complete_code, generate_tests

    calls = []

    def generate(model, *_args, **_kwargs):
        calls.append(model)
        return {"success": True, "text": "def test_example():\n    assert True\n"}

    service = SimpleNamespace(config={"models": {"primary": "primary", "fast_code": "legacy"}},
                              _generate=generate)
    complete_code(service, {"prefix": "def example():\n"})
    generate_tests(service, {"code": "def example(): return True", "framework": "pytest"})
    assert calls == ["primary", "primary"]
