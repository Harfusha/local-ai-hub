"""The native bridge must wait for the selected semaphore acquisition budget."""
from unittest.mock import patch

import pytest

from tools import desktop


@pytest.mark.parametrize("wait,expected_timeout", [(0, 120.0), (90, 120.0), (300, 330.0), (600, 630.0)])
def test_semaphore_acquisition_preserves_wait_and_allows_time_for_receipt(wait, expected_timeout):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        receipt = {"success": True, "acquired": True, "lease_id": "lease_test"}
        client.post.return_value = receipt

        result = desktop.dispatch(desktop.HubControl(), {
            "op": "semaphore_acquire",
            "args": {
                "name": "model-slot", "id": "desktop-owner", "capacity": 1,
                "ttl_seconds": 300, "timeout": wait, "confirmed": True,
            },
        })

        assert result is receipt
        client.post.assert_called_once_with(
            "/api/coord/semaphore_acquire",
            {"name": "model-slot", "owner": "desktop-owner", "capacity": 1,
             "ttl_seconds": 300, "timeout": wait},
            timeout=expected_timeout,
        )
        client.close.assert_called_once()


@pytest.mark.parametrize("wait", [-1, 601, True, 1.5])
def test_invalid_semaphore_wait_is_rejected_before_dispatch(wait):
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="Wait timeout"):
            desktop.dispatch(desktop.HubControl(), {
                "op": "semaphore_acquire",
                "args": {"name": "model-slot", "id": "desktop-owner", "timeout": wait, "confirmed": True},
            })
        factory.assert_not_called()


def test_semaphore_release_keeps_its_normal_http_budget():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.post.return_value = {"success": True, "released": True}

        desktop.dispatch(desktop.HubControl(), {
            "op": "semaphore_release",
            "args": {"name": "model-slot", "id": "lease_test", "owner": "desktop-owner", "confirmed": True},
        })

        client.post.assert_called_once_with(
            "/api/coord/semaphore_release",
            {"name": "model-slot", "lease_id": "lease_test", "owner": "desktop-owner"},
            timeout=120.0,
        )
        client.close.assert_called_once()
