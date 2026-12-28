from pathlib import Path
import subprocess

from tools import behavioral_selector_runner as runner


def test_grouped_real_pytest_maps_parameters_failures_and_skips(tmp_path, monkeypatch):
    (tmp_path / "test_first.py").write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('value', [1, 2])\n"
        "def test_params(value): assert value > 0\n"
        "def test_failure(): assert False\n"
        "@pytest.mark.skip(reason='fixture')\n"
        "def test_skipped(): assert True\n"
        "class TestGroup:\n"
        "    def test_member(self): assert True\n", encoding="utf-8",
    )
    (tmp_path / "test_second.py").write_text("def test_other(): assert True\n", encoding="utf-8")
    calls = []
    original = subprocess.run

    def capture(command, **kwargs):
        calls.append(command)
        assert kwargs["timeout"] == 180
        return original(command, **kwargs)

    monkeypatch.setattr(runner.subprocess, "run", capture)
    selectors = ["test_first.py::test_params", "test_first.py::test_failure",
                 "test_first.py::test_skipped", "test_first.py::TestGroup::test_member",
                 "test_second.py::test_other", "../outside.py::test_x"]
    outcomes = runner.run_behavioral_selectors(tmp_path, selectors)
    assert outcomes["test_first.py::test_params"] == "passed"
    assert outcomes["test_first.py::TestGroup::test_member"] == "passed"
    assert outcomes["test_first.py::test_failure"] == "failed"
    assert outcomes["test_first.py::test_skipped"] == "not_passed"
    assert outcomes["test_second.py::test_other"] == "passed"
    assert outcomes["../outside.py::test_x"] == "not_passed"
    assert len(calls) == 2
    assert list(outcomes) == sorted(selectors)


def test_timeout_and_invalid_report_fail_closed(tmp_path, monkeypatch):
    (tmp_path / "test_sample.py").write_text("def test_example(): assert True\n", encoding="utf-8")
    selector = "test_sample.py::test_example"

    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("pytest", 180)

    monkeypatch.setattr(runner.subprocess, "run", timeout)
    assert runner.run_behavioral_selectors(tmp_path, [selector]) == {selector: "report_unavailable"}

    def malformed(command, **_kwargs):
        report = next(arg.removeprefix("--junitxml=") for arg in command if arg.startswith("--junitxml="))
        Path(report).write_text("<invalid", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(runner.subprocess, "run", malformed)
    assert runner.run_behavioral_selectors(tmp_path, [selector]) == {selector: "report_unavailable"}


def test_wrong_class_or_missing_cases_cannot_pass(tmp_path, monkeypatch):
    (tmp_path / "test_sample.py").write_text("def test_example(): assert True\n", encoding="utf-8")
    selector = "test_sample.py::test_example"

    def wrong_report(command, **_kwargs):
        report = next(arg.removeprefix("--junitxml=") for arg in command if arg.startswith("--junitxml="))
        Path(report).write_text('<testsuite><testcase classname="other" name="test_example"/></testsuite>',
                                encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(runner.subprocess, "run", wrong_report)
    assert runner.run_behavioral_selectors(tmp_path, [selector]) == {selector: "not_passed"}
