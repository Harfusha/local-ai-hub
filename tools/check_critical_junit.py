"""Reject missing, failed or unexpectedly skipped Windows critical tests."""
from __future__ import annotations

import argparse
import re
from pathlib import Path
import xml.etree.ElementTree as ET


# These tests require POSIX primitives and have Windows-specific counterparts.
WINDOWS_EXPECTED_SKIPS = {
    ("tests.test_command_rollback", "test_rollback_preserves_concurrent_replacement_when_removing_created_path"): "POSIX atomic no-replace rollback quarantine",
    ("tests.test_command_rollback", "test_rollback_snapshot_rejects_parent_symlink_swapped_after_resolve"): "POSIX root-parent symlink race regression",
    ("tests.test_command_rollback", "test_rollback_restore_rejects_replaced_root_path"): "POSIX root identity replacement regression",
    ("tests.test_command_rollback", "test_rollback_restore_stays_inside_pinned_root_if_path_moves_after_check"): "POSIX pinned-root restore race regression",
    ("tests.test_command_rollback", "test_execute_does_not_kill_or_reap_after_tree_cleanup_is_unconfirmed"): "Windows Job Object cleanup is verified in process lifecycle tests",
    ("tests.test_command_rollback", "test_rollback_exchange_primitive_swaps_entries_atomically"): "POSIX atomic directory-entry exchange",
}


def critical_cohort_modules(workflow: Path) -> tuple[str, ...]:
    """Read the fixed file cohort from the named CI step, failing on unsupported selectors."""
    text = workflow.read_text(encoding="utf-8")
    try:
        job = text.split("\n  critical-coverage:\n", 1)[1]
        step = job.split("      - name: Run fixed critical regression cohort\n", 1)[1].split("\n      - ", 1)[0]
    except IndexError as exc:
        raise ValueError("Critical cohort step missing") from exc
    selectors = [line.strip() for line in step.splitlines() if line.strip().startswith("tests/")]
    if not selectors or len(set(selectors)) != len(selectors) or any(
        re.fullmatch(r"tests/(?:[A-Za-z_][A-Za-z_0-9]*/)*test_[A-Za-z_0-9]+\.py(?:::[A-Za-z_][A-Za-z_0-9]*)*", item) is None
        for item in selectors
    ):
        raise ValueError("Critical cohort must contain distinct test selectors")
    result = []
    for item in selectors:
        path, *nodes = item.split("::")
        result.append("::".join((path[:-3].replace("/", "."), *nodes)))
    return tuple(result)


def check_junit(path: Path, *, required_modules: tuple[str, ...] = ()) -> list[str]:
    """Return gate failures for the fixed Windows critical regression cohort."""
    try:
        if path.stat().st_size > 32 * 1024 * 1024:
            return ["JUnit report exceeds 32 MiB"]
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError, ValueError):
        return ["JUnit report is missing or invalid"]
    if root.tag not in {"testsuite", "testsuites"}:
        return ["Unexpected JUnit root"]
    suites = list(root.iter("testsuite"))
    if not suites:
        return ["JUnit report contains no test suites"]
    for suite in suites:
        direct = suite.findall("testcase")
        counts = {
            "tests": len(direct),
            "skipped": sum(case.find("skipped") is not None for case in direct),
            "failures": sum(case.find("failure") is not None for case in direct),
            "errors": sum(case.find("error") is not None for case in direct),
        }
        if any(suite.get(key) != str(value) for key, value in counts.items()):
            return ["JUnit suite counts do not match test cases"]
    cases = list(root.iter("testcase"))
    if not cases:
        return ["JUnit report contains no test cases"]
    if len(cases) != sum(len(suite.findall("testcase")) for suite in suites):
        return ["JUnit test cases must belong to a suite"]
    issues = []
    identities = [(case.get("classname", ""), case.get("name", "")) for case in cases]
    if len(set(identities)) != len(identities) or any(not all(identity) for identity in identities):
        issues.append("Duplicate or missing critical test identity")
    for selector in required_modules:
        *classes, test = selector.split("::") if "::" in selector else (selector, "")
        classname = ".".join(classes)
        if not any((actual == classname or actual.startswith(classname + "."))
                   and (not test or name.split("[", 1)[0] == test) for actual, name in identities):
            issues.append(f"Missing critical module: {selector}")
    passed = 0
    for case in cases:
        identity = (case.get("classname", ""), case.get("name", ""))
        if case.find("failure") is not None or case.find("error") is not None:
            issues.append(f"Failed: {identity[0]}::{identity[1]}")
        elif (skip := case.find("skipped")) is not None:
            if skip.get("type") != "pytest.skip" or WINDOWS_EXPECTED_SKIPS.get(identity) != skip.get("message"):
                issues.append(f"Unexpected skip: {identity[0]}::{identity[1]}")
        else:
            passed += 1
    if not passed:
        issues.append("No critical test executed successfully")
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml"
    try:
        issues = check_junit(args.report, required_modules=critical_cohort_modules(workflow))
    except (OSError, ValueError):
        issues = ["Critical cohort definition unavailable or invalid"]
    if issues:
        for issue in issues[:30]:
            print(issue)
        print(f"Critical JUnit gate failed ({len(issues)} issues)")
        return 1
    print("Critical JUnit gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
