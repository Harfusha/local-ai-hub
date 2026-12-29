from types import SimpleNamespace

import pytest

from local_ai_hub import leases


@pytest.fixture
def store_and_clock(tmp_path, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(leases, "time", SimpleNamespace(time=lambda: clock[0]))
    return leases.ScopeLeaseStore(tmp_path / "state"), clock, str(tmp_path / "repo")


def test_expiry_reap_removes_only_unbacked_waits(store_and_clock):
    store, clock, root = store_and_clock
    assert store.claim(owner="blocker", root=root, paths=["a"], ttl_seconds=10)["success"]
    assert store.claim(owner="blocker", root=root, paths=["b"], ttl_seconds=100)["success"]
    assert not store.claim(owner="wait_a", root=root, paths=["a/file"])["success"]
    assert not store.claim(owner="wait_b", root=root, paths=["b/file"])["success"]
    clock[0] = 131
    result = store.reap_expired()
    assert result["reaped_leases"] == 1
    assert result["reaped_waits"] == 1
    assert [(w["owner"], w["blocked_by"]) for w in store.waits(root)] == [("wait_b", "blocker")]


def test_reclaim_does_not_resurrect_expired_edge(store_and_clock):
    store, clock, root = store_and_clock
    assert store.claim(owner="blocker", root=root, paths=["a"], ttl_seconds=10)["success"]
    assert not store.claim(owner="waiter", root=root, paths=["a"])["success"]
    clock[0] = 131
    assert store.claim(owner="blocker", root=root, paths=["a"])["success"]
    assert store.waits(root) == []
    assert store.claim(owner="waiter", root=root, paths=["b"])["success"]


def test_release_keeps_other_path_wait_and_cleans_released_path(store_and_clock):
    store, _, root = store_and_clock
    first = store.claim(owner="blocker", root=root, paths=["a"])
    second = store.claim(owner="blocker", root=root, paths=["b"])
    assert first["success"] and second["success"]
    assert not store.claim(owner="wait_a", root=root, paths=["a/file"])["success"]
    assert not store.claim(owner="wait_b", root=root, paths=["b/file"])["success"]
    assert store.release(owner="blocker", lease_id=first["lease_id"])["success"]
    assert [w["owner"] for w in store.waits(root)] == ["wait_b"]
    assert store.release(owner="blocker", lease_id=second["lease_id"])["success"]
    assert store.waits(root) == []


def test_new_contention_replaces_previous_wait_edges(store_and_clock):
    store, _, root = store_and_clock
    assert store.claim(owner="one", root=root, paths=["a"])["success"]
    assert store.claim(owner="two", root=root, paths=["b"])["success"]
    assert not store.claim(owner="waiter", root=root, paths=["a"])["success"]
    assert not store.claim(owner="waiter", root=root, paths=["b"])["success"]
    assert [(w["owner"], w["blocked_by"]) for w in store.waits(root)] == [("waiter", "two")]


def test_release_owner_cancels_wait_without_held_lease(store_and_clock):
    store, _, root = store_and_clock
    assert store.claim(owner="blocker", root=root, paths=["a"])["success"]
    assert not store.claim(owner="waiter", root=root, paths=["a"])["success"]
    assert store.release_owner(owner="waiter")["success"]
    assert store.waits(root) == []
