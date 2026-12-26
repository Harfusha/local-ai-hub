import pytest

from local_ai_hub.client import HubClient


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), -float("inf"), -1, True, "1", 10**400])
def test_invalid_timeout_is_rejected_before_transport(timeout):
    client = HubClient.__new__(HubClient)
    for call in (client.request, client.get):
        result = call("/api/status", timeout=timeout)
        assert result["success"] is False and result["preflight"] is True
        assert result["terminal"] is True and result["retryable"] is False
    with pytest.raises(ValueError, match="finite nonnegative"):
        next(client.stream_events(timeout=timeout))
