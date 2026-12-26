import pytest

from local_ai_hub.preprocess_status import _project_recovery_action


@pytest.mark.parametrize(
    ("paused", "code", "expected"),
    [
        (True, None, "inspect_unknown_outcome"),
        (True, "", "inspect_unknown_outcome"),
        (True, "known_failure", "preprocess_resume"),
        (True, "rag_outcome_unknown", "inspect_unknown_outcome"),
        (False, None, "wait_for_retry"),
    ],
)
def test_error_recovery_requires_evidence_before_replay(paused, code, expected):
    assert _project_recovery_action("error", paused, code, 0, 0) == expected
