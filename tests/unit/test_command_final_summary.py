"""Deferred output fixtures; these tests never invoke pytest subprocesses."""

import pytest

from local_ai_hub.command_summary import pytest_output_summary
from local_ai_hub.response_budget import budget_response


def test_long_skip_details_do_not_replace_reported_counts():
    output = "SKIPPED tests/long_path.py: missing optional dependency\n" * 2000
    output += "================ 59 passed, 3 skipped in 4.25s ================\n"
    summary = pytest_output_summary(output, "")
    assert summary == {
        "framework": "pytest", "source": "captured_final_summary",
        "counts": {"passed": 59, "skipped": 3}, "elapsed_seconds": 4.25,
    }
    bounded = budget_response({"success": True, "stdout": output, "test_summary": summary},
                              max_tokens=400, protected_keys=("test_summary",))
    assert bounded["test_summary"] == summary
    assert "output_artifact_id" not in bounded


@pytest.mark.parametrize("output", ["tests.py .... [100%]", "59 passed", "3 failed in ??s", "test says 8 passed in 0.1s"])
def test_progress_or_incomplete_output_never_invents_summary(output):
    assert pytest_output_summary(output, "") is None


def test_failed_count_and_ansi_summary_are_preserved():
    result = pytest_output_summary("\x1b[31m2 failed, 1 error, 3 warnings in 0.30s\x1b[0m\n", "")
    assert result["counts"] == {"failed": 2, "errors": 1, "warnings": 3}


def test_latest_framework_summary_wins():
    result = pytest_output_summary("1 passed in 0.10s\n2 passed in 0.20s\n", "")
    assert result["counts"] == {"passed": 2}


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_pytest9_subtests_counts_are_reported_separately_and_survive_budget(stream):
    output = "Synthetic progress line\n" * 4000
    output += ("================ 1 failed, 289 passed, 1 skipped, 3 warnings, "
               "714 subtests passed, 2 subtests failed, 4 subtests skipped in 64.25s (0:01:04) ================\n")
    stdout, stderr = (output, "") if stream == "stdout" else ("", output)
    summary = pytest_output_summary(stdout, stderr)
    assert summary == {
        "framework": "pytest", "source": "captured_final_summary",
        "counts": {"failed": 1, "passed": 289, "skipped": 1, "warnings": 3,
                   "subtests passed": 714, "subtests failed": 2, "subtests skipped": 4},
        "elapsed_seconds": 64.25,
    }
    bounded = budget_response({"success": False, "stdout": stdout, "stderr": stderr,
                               "test_summary": summary}, max_tokens=400, protected_keys=("test_summary",))
    assert bounded["test_summary"] == summary


def test_pytest9_latest_subtest_summary_replaces_earlier_regular_summary():
    summary = pytest_output_summary("1 passed in 0.10s\n"
                                    "\x1b[32m289 passed, 714 subtests passed in 1.20s\x1b[0m\n", "")
    assert summary["counts"] == {"passed": 289, "subtests passed": 714}
    assert summary["elapsed_seconds"] == 1.20


@pytest.mark.parametrize("output, expected", [
    ("1 passed, 0 subtests passed in 0.10s", {"passed": 1, "subtests passed": 0}),
    ("1 failed, 1 subtests failed in 0.20s", {"failed": 1, "subtests failed": 1}),
    ("1 passed, 1 subtests skipped in 0.30s", {"passed": 1, "subtests skipped": 1}),
])
def test_pytest9_exact_single_category_and_zero_count(output, expected):
    summary = pytest_output_summary(output, "")
    assert summary is not None
    assert summary["counts"] == expected


@pytest.mark.parametrize("output", [
    "1 passed, 2 subtests passed, 3 subtests passed in 0.10s",
    "1 passed, 2 subtests failed, 3 subtests failed in 0.10s",
    "1 passed, 2 subtests skipped, 3 subtests skipped in 0.10s",
    "1 passed, 2 subtests error in 0.10s",
    "1 passed, 2 subtest passed in 0.10s",
    "1 passed, 2 subtests  passed in 0.10s",
    "1 passed, 2 subtests passed",  # No elapsed time: not final evidence.
    "prefix: 1 passed, 2 subtests passed in 0.10s",
])
def test_pytest9_unknown_duplicate_and_incomplete_subtest_labels_are_not_summaries(output):
    assert pytest_output_summary(output, "") is None
