"""Runtime dashboards keep degraded evidence and never start a model."""
from unittest.mock import patch

import pytest

from tools import desktop


@pytest.mark.parametrize("view", ["Search runtimes", "Optimization"])
@pytest.mark.parametrize("period", ["process", "window"])
def test_runtime_views_read_the_bounded_status_without_inference(view, period):
    snapshot = {
        "success": False, "hub_online": True, "degraded": True,
        "dependency_status": {"embeddings": {"degraded": True, "reason": "unavailable"}},
        "embeddings": {"enabled": True, "loaded": False},
        "autotune": {"enabled": True, "models": {}},
    }
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = snapshot
        result = desktop.HubControl().read(view, period=period)
        assert result is snapshot
        client.get.assert_called_once_with(
            f"/api/live/status?light=1&scope={period}",
            timeout=15.0, requires_heavy_work=False,
        )
        client.post.assert_not_called()
        client.close.assert_called_once()
        assert factory.call_args.kwargs["auto_start"] is False


@pytest.mark.parametrize("view", ["Search runtimes", "Optimization"])
def test_runtime_views_do_not_turn_an_unknown_outcome_into_a_dashboard(view):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {
            "success": False, "hub_online": True, "degraded": True,
            "dependency_status": {}, "outcome_unknown": True, "error": "unknown outcome",
        }
        with pytest.raises(RuntimeError, match="unknown outcome"):
            desktop.HubControl().read(view)
        client.post.assert_not_called()
        client.close.assert_called_once()
