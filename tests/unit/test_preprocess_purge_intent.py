from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.preprocess_registry import PreprocessRegistryMixin
from local_ai_hub.service_review import ServiceReviewMixin


class PreprocessProbe(ServiceReviewMixin):
    pass


@pytest.mark.parametrize("action", ["start", "register", "preprocess", "refresh", "force_refresh",
                                    "refresh_business_logic", "unregister", "remove", "delete", "cancel", "stop"])
@pytest.mark.parametrize("root_fields", [{}, {"root": None}, {"root": " "}, {"root": "."}])
def test_project_mutations_require_explicit_root(action, root_fields):
    preprocessor = Mock()
    probe = PreprocessProbe()
    probe.preprocessor = preprocessor
    result = probe.preprocess({"action": action, "purge_data": True, **root_fields})
    assert result["error_code"] == "project_root_required"
    assert result["operation_not_started"] and result["terminal"]
    assert not preprocessor.mock_calls


@pytest.mark.parametrize("value", ["false", "true", 0, 1, None, [], {}])
def test_unregister_rejects_non_boolean_purge_without_touching_storage(value):
    probe = PreprocessProbe()
    probe.preprocessor = PreprocessRegistryMixin()
    result = probe.preprocess({"action": "unregister", "root": "unused", "purge_data": value})
    assert result["error_code"] == "invalid_request"
    assert result["operation_not_started"] is True


@pytest.mark.parametrize("options, expected", [({}, False), ({"purge_data": True}, True)])
def test_unregister_passes_only_explicit_purge_intent(options, expected):
    unregister = Mock(return_value={"success": True})
    probe = PreprocessProbe()
    probe.preprocessor = SimpleNamespace(unregister=unregister)
    assert probe.preprocess({"action": "unregister", "root": "unused", **options})["success"]
    unregister.assert_called_once_with("unused", purge_data=expected)
