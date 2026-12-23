from unittest.mock import Mock

from local_ai_hub.services import ServiceDelegationMixin


def test_optional_laya_does_not_fetch_repository_context_without_evidence(tmp_path):
    service = ServiceDelegationMixin()
    service.laya_advisory_available = lambda: True
    service._available_laya_model_route_options = Mock()
    service.evaluate_laya_advisory = Mock()
    service._hybrid_context = Mock(side_effect=AssertionError("unexpected retrieval"))
    assert service._request_laya_model_route({"root": str(tmp_path)}, {}, "task", "") is None
    service._hybrid_context.assert_not_called()
    service.evaluate_laya_advisory.assert_not_called()
