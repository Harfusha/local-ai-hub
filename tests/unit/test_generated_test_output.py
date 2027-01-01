from types import SimpleNamespace

import pytest

from local_ai_hub.service_code_assist import generate_tests


@pytest.mark.parametrize("output,code", [
    (None, "model_empty_response"),
    ("   ", "model_empty_response"),
    ("```python\n  \n```", "model_empty_response"),
    ("```python\ndef test_example():", "model_output_incomplete"),
])
def test_generated_tests_reject_missing_code(output, code):
    services = SimpleNamespace(
        code_index=None, config={"models": {"fast_code": "fixture"}}, _generate=lambda *_a, **_kw: {"success": True, "text": output},
    )
    result = generate_tests(services, {"code": "def f(): return 1", "framework": "pytest"})
    assert result["success"] is False
    assert result["error_code"] == code


def test_generated_tests_accept_fenced_code():
    services = SimpleNamespace(
        code_index=None, config={"models": {"fast_code": "fixture"}}, _generate=lambda *_a, **_kw: {
            "success": True, "text": "```python\ndef test_f():\n    assert f() == 1\n```",
        },
    )
    result = generate_tests(services, {"code": "def f(): return 1", "framework": "pytest"})
    assert result["success"] is True
    assert result["test_code"] == "def test_f():\n    assert f() == 1"


@pytest.mark.parametrize("output", [
    "Here are the requested tests:",
    "```python\ndef test_f(:\n    assert True\n```",
])
def test_generated_tests_report_invalid_python_without_running_it(output):
    services = SimpleNamespace(
        code_index=None, config={"models": {"fast_code": "fixture"}}, _generate=lambda *_a, **_kw: {"success": True, "text": output},
    )
    result = generate_tests(services, {"code": "def f(): return 1", "framework": "pytest"})
    assert result["success"] is False
    assert result["error_code"] == "model_output_invalid_python"
    assert result["complete"] is False
    assert result["test_code"]


def test_generated_tests_use_requested_workspace_file(tmp_path):
    (tmp_path / "subject.py").write_text("def answer(): return 42\n", encoding="utf-8")
    prompts = []

    def generate(_model, prompt, *_args, **_kwargs):
        prompts.append(prompt)
        return {"success": True, "text": "def test_answer(): assert answer() == 42"}

    services = SimpleNamespace(code_index=None, config={"models": {"fast_code": "fixture"}}, _generate=generate)
    result = generate_tests(services, {"root": str(tmp_path), "file": "subject.py", "symbol": "answer"})
    assert result["success"] is True
    assert "def answer(): return 42" in prompts[0]
    rejected = generate_tests(services, {"root": str(tmp_path), "file": "../outside.py"})
    assert rejected["success"] is False
    assert len(prompts) == 1


def test_generated_tests_without_source_do_not_invoke_model():
    services = SimpleNamespace(code_index=None, config={}, _generate=lambda *_a, **_kw: pytest.fail("unexpected inference"))
    result = generate_tests(services, {"symbol": "missing"})
    assert result["error_code"] == "source_unavailable"


def test_generated_tests_use_index_location_only_in_requested_file(tmp_path):
    (tmp_path / "subject.py").write_text("# filler\n" * 100 + "def answer(): return 42\n", encoding="utf-8")
    prompts = []

    def generate(_model, prompt, *_args, **_kwargs):
        prompts.append(prompt)
        return {"success": True, "text": "def test_answer(): assert answer() == 42"}

    index = SimpleNamespace(inspect_symbol=lambda *_args: {"success": True, "path": "subject.py", "line": 101})
    services = SimpleNamespace(code_index=index, config={"models": {"fast_code": "fixture"}}, _generate=generate)
    result = generate_tests(services, {"root": str(tmp_path), "file": "subject.py", "symbol": "answer"})
    assert result["success"] is True
    assert "def answer(): return 42" in prompts[0]
