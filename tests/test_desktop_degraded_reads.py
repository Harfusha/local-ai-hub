from types import SimpleNamespace

import pytest

from tools.desktop import HubControl, checked_post


class DegradedClient:
    def __init__(self, retryable=True):
        self.posts = []
        self.gets = []
        self.closed = False
        self._readiness_local = SimpleNamespace(retryable=retryable)

    def _online(self, **kwargs):
        return False

    def get(self, path, **kwargs):
        self.gets.append(path)
        if path == "/health":
            assert kwargs["startup_preflight_complete"] is True
            return {"success": True, "hub_online": True}
        if path == "/api/preprocess/projects?page=1&offset=0&limit=100":
            return {"success": True, "projects": [], "scope": "all_projects", "offset": 0,
                    "inventory_revision": "a" * 64, "total_projects": 0, "next_offset": None}
        raise AssertionError(path)

    def post(self, path, payload, **kwargs):
        self.posts.append((path, payload))
        return {"success": True}

    def close(self):
        self.closed = True


def test_degraded_hub_allows_readonly_views_and_journal_inventory(monkeypatch):
    client = DegradedClient()
    control = HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)
    assert control.online()
    assert control.read("Projects")["projects"] == []
    assert client.gets == ["/health", "/health", "/api/preprocess/projects?page=1&offset=0&limit=100"]
    assert checked_post(control, "/api/recovery-journal", {"action": "inventory"})["success"]
    assert client.posts == [("/api/recovery-journal", {"action": "inventory"})]


def test_degraded_hub_still_blocks_mutations(monkeypatch):
    client = DegradedClient()
    control = HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)
    with pytest.raises(RuntimeError, match="not reachable"):
        checked_post(control, "/api/config/update", {"action": "update"})
    assert client.posts == []


@pytest.mark.parametrize("retryable", [None, False])
def test_unknown_or_non_retryable_readiness_does_not_probe_health(monkeypatch, retryable):
    client = DegradedClient(retryable=retryable)
    control = HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)

    assert not control.online()
    with pytest.raises(RuntimeError, match="not reachable"):
        control.read("Projects")
    assert client.gets == []
