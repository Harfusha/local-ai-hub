from __future__ import annotations

import subprocess
from unittest.mock import Mock

from local_ai_hub import process_utils
from local_ai_hub.call_graph_diff import analyze_call_graph_diff


def test_call_graph_diff_uses_bounded_capture_and_marks_complete(tmp_path, monkeypatch):
    result = subprocess.CompletedProcess(["git"], 0, stdout="", stderr="")
    run = Mock(return_value=result)
    monkeypatch.setattr(process_utils, "run_hidden", run)

    response = analyze_call_graph_diff(tmp_path, None, lambda *_args: [])

    assert response["success"] is True
    assert response["analysis_complete"] is True
    assert run.call_args.kwargs["timeout"] == 15
    assert run.call_args.kwargs["max_output_bytes"] == 1_000_000


def test_call_graph_diff_does_not_turn_truncated_diff_into_no_changes(tmp_path, monkeypatch):
    result = subprocess.CompletedProcess(["git"], 0, stdout="diff --git a/a.py b/a.py\n", stderr="")
    result.stdout_truncated = True
    monkeypatch.setattr(process_utils, "run_hidden", Mock(return_value=result))

    response = analyze_call_graph_diff(tmp_path, None, lambda *_args: [])

    assert response["success"] is False
    assert response["analysis_complete"] is False
    assert response["error_code"] == "git_diff_incomplete"
    assert response["retryable"] is False
    assert "breaking_callers" not in response


def test_call_graph_diff_reports_git_failure_instead_of_empty_analysis(tmp_path, monkeypatch):
    result = subprocess.CompletedProcess(["git"], 128, stdout="", stderr="fatal: no HEAD")
    monkeypatch.setattr(process_utils, "run_hidden", Mock(return_value=result))

    response = analyze_call_graph_diff(tmp_path, None, lambda *_args: [])

    assert response["success"] is False
    assert response["error_code"] == "git_diff_failed"
    assert response["analysis_complete"] is False
