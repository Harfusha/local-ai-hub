import pytest

from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin


@pytest.mark.parametrize(
    ("result", "delay"),
    [
        ({"preempted": True, "terminal": True}, 0),
        ({"preempted": True, "retry_after_seconds": 12}, 12),
        ({"preempted": True, "outcome_unknown": True}, None),
        ({"preempted": True, "cleanup_unconfirmed": True}, None),
        ({"preempted": True, "in_progress": True}, None),
        ({"preempted": True, "_lah_partial_response": True}, None),
        ({"terminal": True, "retryable": True}, None),
        ({"retryable": True}, 60),
    ],
)
def test_file_card_deferral_only_reschedules_confirmed_preemption(result, delay):
    assert PreprocessCardStoreMixin._file_card_deferral_delay(result) == delay
