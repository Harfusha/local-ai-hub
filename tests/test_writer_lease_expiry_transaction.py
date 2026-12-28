from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from local_ai_hub import leases


def test_claim_expiry_starts_after_write_lock(monkeypatch, tmp_path: Path):
    store = leases.ScopeLeaseStore(tmp_path)
    clock = [100.0]
    transaction = leases.write_transaction

    @contextmanager
    def delayed_transaction(connection, **kwargs):
        with transaction(connection, **kwargs):
            clock[0] = 200.0
            yield

    monkeypatch.setattr(leases, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(leases, "write_transaction", delayed_transaction)
    result = store.claim(owner="worker", root=str(tmp_path), paths=["a.py"], ttl_seconds=30)
    assert result["success"] is True
    assert result["expires_at"] == 230.0


def test_renew_cannot_revive_lease_expired_while_waiting(monkeypatch, tmp_path: Path):
    store = leases.ScopeLeaseStore(tmp_path)
    clock = [100.0]
    monkeypatch.setattr(leases, "time", SimpleNamespace(time=lambda: clock[0]))
    claim = store.claim(owner="worker", root=str(tmp_path), paths=["a.py"], ttl_seconds=30)
    assert claim["success"] is True
    transaction = leases.write_transaction

    @contextmanager
    def delayed_transaction(connection, **kwargs):
        with transaction(connection, **kwargs):
            clock[0] = 131.0
            yield

    monkeypatch.setattr(leases, "write_transaction", delayed_transaction)
    result = store.renew(owner="worker", lease_id=claim["lease_id"], ttl_seconds=30)
    assert result["success"] is False
