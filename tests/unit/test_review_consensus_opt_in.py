import pytest

from local_ai_hub.service_review import ServiceReviewMixin


class ReviewProbe(ServiceReviewMixin):
    def repo_diff(self, *args, **kwargs):
        pytest.fail("invalid consensus must be rejected before collecting a diff")


@pytest.mark.parametrize("consensus", ["false", "true", 0, 1, [], {}])
def test_consensus_requires_explicit_boolean(consensus):
    result = ReviewProbe().review_diff({"consensus": consensus})
    assert result["error_code"] == "invalid_request"
    assert result["operation_not_started"] is True
