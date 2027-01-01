import pytest

from local_ai_hub import http_server
from tests import test_nomic_shadow_api as api


@pytest.mark.parametrize("retained", [False, True])
def test_failed_stage_reports_only_safe_retention(retained):
    result, calls = api.ShadowApiTests()._call_admin(api.payload(), {
        "success": False, "error_code": "nomic_final_candidate_rejected",
        "staging_retained": retained, "index_path": "private/stage.sqlite3",
        "error": "private internal failure",
    })
    status, body = http_server._api_result_http_response(result)
    assert len(calls) == 1
    assert status == 409
    assert body["success"] is False
    if retained:
        assert body["staging_retained"] is True
    else:
        assert "staging_retained" not in body
    assert "index_path" not in body and "error" not in body
    assert body["activation_allowed"] is False


@pytest.mark.parametrize("fields", [
    *({"source_count": 0, "staging_retained": value} for value in (True, None, 1, "false")),
    {}, {"source_count": False}, {"source_count": -1}, {"source_count": "0"}, {"source_count": 0.0},
])
def test_prepared_summary_requires_consistent_retention_and_source_count(fields):
    result, calls = api.ShadowApiTests()._call_admin(api.payload(), {
        "success": True, "candidate_only": True, "production_authorized": False,
        "qualified": False, "activation_allowed": False, "owner_receipt_verified": True,
        **fields,
        "identity": {"device": "cpu", "identity_sha256": "b" * 64},
        "artifact_binding": {"terminal_receipt_sha256": "c" * 64, "artifact_sha256": "a" * 64},
    })
    status, body = http_server._api_result_http_response(result)
    assert len(calls) == 1
    assert status == 503
    assert body["success"] is False and body["outcome_unknown"] is True
    assert body["activation_allowed"] is False
    assert not ({"candidate_identity_sha256", "owner_receipt_sha256", "artifact_sha256"} & body.keys())
