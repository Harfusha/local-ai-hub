from pathlib import Path
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

from tools.check_critical_junit import WINDOWS_EXPECTED_SKIPS, check_junit, critical_cohort_modules


def _report(path: Path, cases: list[tuple[str, str, str | None, str]]) -> Path:
    root = ET.Element("testsuites")
    suite = ET.SubElement(root, "testsuite", tests=str(len(cases)),
                          skipped=str(sum(case[2] == "skipped" for case in cases)),
                          failures=str(sum(case[2] == "failure" for case in cases)), errors="0")
    for classname, name, outcome, message in cases:
        case = ET.SubElement(suite, "testcase", classname=classname, name=name)
        if outcome:
            ET.SubElement(case, outcome, type="pytest.skip", message=message)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def test_critical_junit_accepts_only_named_platform_skips(tmp_path):
    identity, reason = next(iter(WINDOWS_EXPECTED_SKIPS.items()))
    cases = [("tests.example", "test_executed", None, ""), (*identity, "skipped", reason)]
    assert check_junit(_report(tmp_path / "report.xml", cases)) == []
    cases[-1] = (*identity, "skipped", "dependency unavailable")
    assert "Unexpected skip" in check_junit(_report(tmp_path / "report.xml", cases))[0]


def test_critical_junit_rejects_missing_invalid_empty_and_failed_reports(tmp_path):
    report = tmp_path / "report.xml"
    assert check_junit(report)
    report.write_text("<broken", encoding="utf-8")
    assert check_junit(report)
    assert check_junit(_report(report, []))
    assert check_junit(_report(report, [("tests.example", "test_fail", "failure", "")]))
    identity, reason = next(iter(WINDOWS_EXPECTED_SKIPS.items()))
    assert check_junit(_report(report, [(*identity, "skipped", reason)]))


def test_critical_junit_rejects_xfail_even_for_platform_skip(tmp_path):
    identity, reason = next(iter(WINDOWS_EXPECTED_SKIPS.items()))
    report = _report(tmp_path / "report.xml", [("tests.example", "test_ok", None, ""), (*identity, "skipped", reason)])
    tree = ET.parse(report)
    tree.find(".//skipped").set("type", "pytest.xfail")
    tree.write(report, encoding="utf-8")
    assert check_junit(report)
    tree.find(".//testsuite").set("skipped", "1")
    tree.write(report, encoding="utf-8")
    assert "Unexpected skip" in check_junit(report)[0]


def test_critical_junit_rejects_inconsistent_counts(tmp_path):
    report = _report(tmp_path / "report.xml", [("tests.example", "test_ok", None, "")])
    tree = ET.parse(report)
    tree.find(".//testsuite").set("tests", "2")
    tree.write(report, encoding="utf-8")
    assert "counts" in check_junit(report)[0]


def test_critical_junit_requires_each_ci_module_and_unique_cases(tmp_path):
    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml"
    modules = critical_cohort_modules(workflow)
    assert "tests.test_audit_critical_junit_gate" in modules
    assert "tests.unit.test_rollback_exchange_identity" in modules
    cases = [(module.split("::")[0], module.split("::")[1] if "::" in module else "test_ok", None, "")
             for module in modules]
    report = tmp_path / "report.xml"
    assert check_junit(_report(report, cases), required_modules=modules) == []
    missing = check_junit(_report(report, cases[:-1]), required_modules=modules)
    assert any("Missing critical module" in issue for issue in missing)
    duplicate = check_junit(_report(report, cases + [cases[0]]), required_modules=modules)
    assert any("Duplicate" in issue for issue in duplicate)


def test_critical_gate_accepts_real_pytest_junit_identity(tmp_path):
    root = Path(__file__).resolve().parents[1]
    report = tmp_path / "critical.xml"
    node = "test_critical_workflow_enforces_junit_gate_after_cohort"
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    for key in list(env):
        if key.startswith("COV_CORE_"):
            env.pop(key)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-n", "0", "-o", "addopts=", "--import-mode=importlib",
         "-p", "no:cacheprovider", "-q", f"{Path(__file__).resolve()}::{node}", f"--junitxml={report}"],
        cwd=root, env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert check_junit(report, required_modules=(f"tests.test_audit_critical_junit_gate::{node}",)) == []
    assert check_junit(report, required_modules=("tests.test_audit_critical_junit_gate::test_absent",))


def test_critical_workflow_enforces_junit_gate_after_cohort():
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    job = workflow.split("  critical-coverage:", 1)[1].split("\n  package:", 1)[0]
    assert job.index("Run fixed critical regression cohort") < job.index("tools/check_critical_junit.py")
    assert job.index("tools/check_critical_junit.py") < job.index("tools/check_critical_coverage.py")
