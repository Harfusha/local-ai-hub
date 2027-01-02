import json
import threading
from unittest.mock import Mock

import pytest

from local_ai_hub.preprocess import _NonRetryablePreprocessingError
from local_ai_hub.mcp_response_compact import _scoped_preprocess_summary
from local_ai_hub.preprocess_status import _safe_nomic_failure_details, format_status_details
from local_ai_hub.preprocess_scheduler import PreprocessSchedulerMixin


def _detail(phase, counts):
    return format_status_details(
        row={"last_error": "", "retry_after": 0, "paused": 0},
        status_str="running", phase_str=phase, phase_pct=0.0, overall_progress=0.0,
        total_files=2057, effective_file_cards=0, pending_stub_cards=0, rag_files=0,
        hashed_files=0, ci_count=0, det_count=0, source_count=0, module_count=0,
        external_indexes={}, background_gpu=None, bg_allowed=True, project_limit=1,
        phase_progress_counts=counts,
    )[2]


@pytest.mark.parametrize("phase,basis", [
    ("code_index", "code_indexed"), ("deterministic", "deterministic_indexed"),
])
@pytest.mark.parametrize("completed,total,expected", [
    (0, 2057, "0.0%"), (1, 2057, "<0.1%"),
    (2056, 2057, ">99.9%"), (2057, 2057, "100.0%"),
    (1, 10**400, "<0.1%"),
])
def test_file_progress_preserves_real_endpoints(phase, basis, completed, total, expected):
    counts = {"basis": basis, "scope": "registered_files", "unit": "files",
              "completed": completed, "total": total}
    detail = _detail(phase, counts)
    assert f"({expected})" in detail
    assert f"{completed}/{total} files" in detail


@pytest.mark.parametrize("phase,basis", [
    ("code_index", "code_indexed"), ("deterministic", "deterministic_indexed"),
])
def test_unknown_file_progress_is_distinct_from_zero(phase, basis):
    assert "progress unavailable" in _detail(phase, None)
    counts = {"basis": basis, "scope": "registered_files", "unit": "files",
              "completed": 0, "total": 0}
    assert "no registered files" in _detail(phase, counts)
    assert "progress unavailable" in _detail(phase, {**counts, "completed": False})


def test_nomic_failure_details_keep_only_safe_typed_fields():
    valid = {
        "failure_stage": "owned_session_entry",
        "failure_type": "NomicOwnerError",
        "failure_code": "admitted_session_unavailable",
        "error": "must not be exposed",
        "path": "must not be exposed",
    }
    assert _safe_nomic_failure_details(valid) == {
        "failure_stage": "owned_session_entry",
        "failure_type": "NomicOwnerError",
        "failure_code": "admitted_session_unavailable",
    }
    assert _safe_nomic_failure_details({**valid, "failure_stage": "C:\\private\\file"}) is None
    assert _safe_nomic_failure_details({**valid, "failure_type": "OwnerError: secret"}) is None
    assert _safe_nomic_failure_details({**valid, "failure_code": "secret token"}) is None


def test_compact_preprocess_summary_preserves_safe_failure_details():
    details = {
        "failure_stage": "owned_session_entry",
        "failure_type": "NomicOwnerError",
        "failure_code": "admitted_session_unavailable",
    }
    summary = _scoped_preprocess_summary({"projects": [{
        "root": "C:\\repo",
        "phase": "rag",
        "error_code": "nomic_candidate_runtime_failed",
        "failure_details": details,
        "private_stats": {"raw": "excluded"},
    }]})
    assert summary["projects"][0]["failure_details"] == details
    assert "private_stats" not in summary["projects"][0]


def test_scheduler_persists_only_safe_nomic_failure_details():
    scheduler = PreprocessSchedulerMixin.__new__(PreprocessSchedulerMixin)
    scheduler._stats_lock = threading.Lock()
    scheduler._stats = {"errors": 0}
    scheduler.cfg = {}
    scheduler._stop = threading.Event()
    scheduler.telemetry = None
    scheduler._project_row = Mock(return_value={"stats_json": "{}"})
    scheduler._set_project = Mock()
    error = _NonRetryablePreprocessingError(
        "Nomic candidate runtime failed.",
        error_code="nomic_candidate_runtime_failed",
        failure_details={
            "failure_stage": "owned_session_entry",
            "failure_type": "NomicOwnerError",
            "failure_code": "admitted_session_unavailable",
            "path": "C:\\private\\document.md",
        },
    )

    scheduler._record_project_step_failure_owned("C:\\repo", error, 1.0)

    saved = json.loads(scheduler._set_project.call_args.kwargs["stats_json"])
    assert saved["last_failure_details"] == {
        "failure_stage": "owned_session_entry",
        "failure_type": "NomicOwnerError",
        "failure_code": "admitted_session_unavailable",
    }
