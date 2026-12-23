from types import SimpleNamespace

import pytest

from local_ai_hub.service_code_assist import generate_tests


@pytest.mark.parametrize("output, expected", [
    ("pass", False),
    ("class Example(unittest.TestCase):\n    def testValue(self):\n        self.assertTrue(True)", True),
    ("Here are your tests:", False),
    ("def helper():\n    return 1", False),
    ("def test_value():\n    assert 1 == 1", True),
    ("class TestValue:\n    def test_value(self):\n        assert 1 == 1", True),
])
def test_generated_pytest_requires_discoverable_cases(output, expected):
    services = SimpleNamespace(
        config={"models": {"fast_code": "fixture"}},
        _generate=lambda *args, **kwargs: {"success": True, "text": output},
    )
    result = generate_tests(services, {"code": "value = 1", "framework": "pytest"})
    assert result["success"] is expected
    if not expected:
        assert result["complete"] is False


def test_generated_tests_use_full_selected_source(tmp_path):
    source = "value = 1\n" * 6000 + "sentinel = 42\n"
    (tmp_path / "example.py").write_text(source, encoding="utf-8")
    prompts = []

    def generate(model, prompt, *args, **kwargs):
        prompts.append(prompt)
        return {"success": True, "text": "def test_value():\n    assert 1 == 1"}

    services = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, _generate=generate)
    result = generate_tests(services, {"root": str(tmp_path), "path": "example.py", "framework": "pytest"})
    assert result["success"]
    assert "sentinel = 42" in prompts[0]


def test_generated_tests_reject_oversized_file_before_inference(tmp_path):
    (tmp_path / "example.py").write_text("x" * (4 * 1024 * 1024 + 1), encoding="utf-8")
    services = SimpleNamespace(_generate=lambda *args, **kwargs: pytest.fail("unexpected inference"))
    result = generate_tests(services, {"root": str(tmp_path), "path": "example.py"})
    assert "4 MiB read bound" in result["error"]


def test_generated_tests_use_exact_symbol_from_large_file(tmp_path):
    (tmp_path / "example.py").write_text("value = 1\n" * 2500 + "def target():\n    return 42\n",
                                         encoding="utf-8")
    index = SimpleNamespace(inspect_symbol=lambda *args: {
        "success": True, "path": "example.py", "line": 2501, "end_line": 2502,
    })
    prompts = []

    def generate(model, prompt, *args, **kwargs):
        prompts.append(prompt)
        return {"success": True, "text": "def test_target():\n    assert 42 == 42"}

    services = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, code_index=index, _generate=generate)
    result = generate_tests(services, {"root": str(tmp_path), "path": "example.py",
                                      "symbol": "target", "framework": "pytest"})
    assert result["success"]
    assert "def target():" in prompts[0]
    assert "value = 1" not in prompts[0]


def test_generated_tests_resolve_symbol_only_without_using_index_snippet(tmp_path):
    (tmp_path / "example.py").write_text("value = 1\n" * 2500 + "def target():\n    return 42\n",
                                         encoding="utf-8")
    index = SimpleNamespace(inspect_symbol=lambda *args: {
        "success": True, "path": "example.py", "line": 2501, "end_line": 2502,
        "snippet": "incomplete index snippet",
    })
    prompts = []

    def generate(model, prompt, *args, **kwargs):
        prompts.append(prompt)
        return {"success": True, "text": "def test_target():\n    assert 42 == 42"}

    services = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, code_index=index, _generate=generate)
    result = generate_tests(services, {"root": str(tmp_path), "symbol": "target"})
    assert result["success"]
    assert "def target():" in prompts[0]
    assert "incomplete index snippet" not in prompts[0]


def test_cancel_during_source_read_stops_before_inference(tmp_path, monkeypatch):
    import threading
    import local_ai_hub.service_code_assist as assist

    (tmp_path / "example.py").write_text("value = 1\n" * 300, encoding="utf-8")
    cancel = threading.Event()
    reads = []
    original = assist.read_source_document

    def read_then_cancel(*args, **kwargs):
        reads.append(kwargs)
        result = original(*args, **kwargs)
        cancel.set()
        return result

    monkeypatch.setattr(assist, "read_source_document", read_then_cancel)
    services = SimpleNamespace(_generate=lambda *args, **kwargs: pytest.fail("unexpected inference"))
    result = assist.generate_tests(services, {"root": str(tmp_path), "path": "example.py"}, cancel_event=cancel)
    assert result["cancelled"]
    assert len(reads) == 1


def test_cancel_after_classification_skips_optional_advice_and_generation(tmp_path):
    import threading

    cancel = threading.Event()

    def classify(*args):
        cancel.set()
        return {"model": "fixture"}

    services = SimpleNamespace(
        config={"models": {"fast_code": "fixture"}},
        router=SimpleNamespace(classify=classify),
        _request_laya_model_route=lambda *args: pytest.fail("unexpected advice"),
        _generate=lambda *args, **kwargs: pytest.fail("unexpected inference"),
    )
    result = generate_tests(services, {"root": str(tmp_path), "code": "value = 1"}, cancel_event=cancel)
    assert result["cancelled"]
