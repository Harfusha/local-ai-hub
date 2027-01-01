import pytest

from tests import test_nomic_shadow_api as api


@pytest.mark.parametrize("evidence", [
    {"terminal": False},
    {"index_path": "private/secret-stage.sqlite3"},
    {"retryable": 0},
    {"cleanup_unconfirmed": True},
    {"in_progress": True},
    {"outcome_unknown": True},
    {"stale_candidate_retained": True, "artifact_binding": {"artifact_sha256": "a" * 64}},
    {"request_dispatched": True},
    {"terminal": 1},
    {"operation_not_started": 1},
    {"request_not_sent": 1},
    {"cleanup_unconfirmed": 0},
])
def test_expired_result_cannot_claim_dispatch_never_started(evidence):
    result = {
        "success": False, "error_code": "nomic_shadow_request_expired",
        "terminal": True, "retryable": False,
        "operation_not_started": True, "request_not_sent": True,
        "candidate_only": True, "production_authorized": False,
        "activation_allowed": False, "qualified": False,
        **evidence,
    }
    response, calls = api.ShadowApiTests()._call_admin(api.payload(), result)
    assert len(calls) == 1
    assert response["success"] is False
    assert response.get("operation_not_started") is not True
    assert response.get("request_not_sent") is not True
    assert response.get("outcome_unknown") is True
    assert "index_path" not in response
    assert "artifact_binding" not in response
    assert "secret-stage" not in str(response)
    assert response["activation_allowed"] is False
