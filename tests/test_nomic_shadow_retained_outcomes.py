import pytest

from local_ai_hub.rag_outcomes import (
    cancelled_after_dispatch,
    released_shadow_result,
    shadow_outcome_unconfirmed,
)


@pytest.mark.parametrize("stopped", [False, True])
def test_failed_staging_survives_lease_release_without_exposing_paths(stopped):
    failure = {
        "success": False, "error_code": "nomic_shadow_build_failed",
        "staging_retained": True, "index_path": "private/stage.sqlite3",
        "artifact_binding": {"artifact_sha256": "a" * 64},
    }
    result = released_shadow_result(failure, stopped=stopped)
    assert result["success"] is False
    assert result["staging_retained"] is True
    assert result["cleanup_confirmed"] is True
    assert "index_path" not in result
    assert "artifact_binding" not in result
    assert "stale_candidate_retained" not in result
    cancelled = cancelled_after_dispatch(failure)
    assert cancelled["success"] is False
    assert cancelled["staging_retained"] is True
    assert "index_path" not in cancelled
    assert "artifact_binding" not in cancelled
    assert "stale_candidate_retained" not in cancelled


@pytest.mark.parametrize("evidence", [
    {"success": True, "staging_retained": True},
    {"success": True, "staging_retained": 1},
    {"success": False, "staging_retained": 0},
    {"success": False, "staging_retained": None},
    {"success": True, "staging_retained": "false"},
    {"success": True, "source_cleanup_unconfirmed": True},
    {"success": False, "source_cleanup_unconfirmed": True},
])
def test_shadow_outcome_rejects_contradictory_or_unconfirmed_staging(evidence):
    assert shadow_outcome_unconfirmed(evidence)


def test_shadow_outcome_accepts_typed_clean_flags():
    assert not shadow_outcome_unconfirmed({"success": True, "staging_retained": False,
                                           "source_cleanup_unconfirmed": False})
    assert not shadow_outcome_unconfirmed({"success": False, "staging_retained": True})
