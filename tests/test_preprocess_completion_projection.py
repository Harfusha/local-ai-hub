import pytest

from local_ai_hub.preprocess_status import _file_card_enrichment_state, _projected_preprocess_status


@pytest.mark.parametrize(("counts", "enrichment", "status"), [
    ((0, 0, 0), "complete", "complete"),
    ((2, 0, 0), "pending", "waiting"),
    ((0, 1, 0), "outcome_unknown", "error"),
    ((0, 0, 2), "failed", "error"),
    ((1, 1, 2), "outcome_unknown", "error"),
])
def test_index_completion_does_not_hide_unresolved_enrichment(counts, enrichment, status):
    assert _file_card_enrichment_state(*counts) == enrichment
    assert _projected_preprocess_status("complete", enrichment) == status
    assert _projected_preprocess_status("paused", enrichment) == "paused"
