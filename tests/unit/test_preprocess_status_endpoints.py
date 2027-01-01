import pytest

from local_ai_hub.preprocess_status import format_status_details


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
