from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub import http_api_get, registered_operation_inventory as inventory


def test_disabled_coordination_does_not_read_inventory(monkeypatch):
    app = SimpleNamespace(config={"features": {"coord": False}})
    read_scope = Mock(side_effect=AssertionError("scope must not be read"))
    monkeypatch.setattr(inventory, "_authorized_scope", read_scope)
    with pytest.raises(inventory.OperationInventoryDisabled):
        inventory.read_registered_operation_inventory(app, {"kind": ["swarms"]})
    monkeypatch.setattr(http_api_get, "services_module", SimpleNamespace(APP=app))
    handler = SimpleNamespace(_send=Mock())
    http_api_get.HttpGetMixin._handle_get_registered_operations(handler, {"kind": ["swarms"]})
    status, result = handler._send.call_args.args
    assert status == 403 and result["error_code"] == "capability_disabled"
    assert result["terminal"] and not result["retryable"]
    read_scope.assert_not_called()
