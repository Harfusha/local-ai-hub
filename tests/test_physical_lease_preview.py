from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.leases import LEASE_PREVIEW_LIMIT, ScopeLeaseStore
from local_ai_hub import leases


def _fixture(tmp_path: Path):
    root_a = tmp_path / "synthetic-a"
    root_b = tmp_path / "synthetic-b"
    root_a.mkdir()
    root_b.mkdir()
    return ScopeLeaseStore(tmp_path / "state"), str(root_a.resolve()), str(root_b.resolve())


def test_physical_preview_is_root_owned_not_shared_namespace_or_unique_lease_count(tmp_path, monkeypatch):
    store, a, b = _fixture(tmp_path)
    shared = "synthetic-shared"
    first = store.claim(owner="agent-a", root=a, paths=["src/a.py", "src/b.py"],
                        coordination_id=shared, purpose="Synthetic work")
    second = store.claim(owner="agent-b", root=b, paths=["src/foreign.py"], coordination_id=shared)
    assert first["success"] is True and second["success"] is True
    assert {row["root"] for row in store.list(a, coordination_id=shared)} == {a, b}
    with closing(sqlite3.connect(store.path)) as conn:
        before = conn.execute("SELECT COUNT(*) FROM leases").fetchone()[0]

    def forbidden_writer():
        raise AssertionError("Preview opened a writer connection")

    monkeypatch.setattr(store, "_connect", forbidden_writer)
    preview = store.preview_physical(a)
    assert preview["root"] == a and preview["scope"] == "physical_repository"
    assert preview["complete"] is True and preview["waits_included"] is False
    assert preview["checked_rows"] == preview["returned_count"] == 2
    assert {row["root"] for row in preview["leases"]} == {a}
    assert {row["path"] for row in preview["leases"]} == {"src/a.py", "src/b.py"}
    assert {row["lease_id"] for row in preview["leases"]} == {first["lease_id"]}
    assert "total" not in preview and "waits" not in preview
    with closing(sqlite3.connect(store.path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM leases").fetchone()[0] == before


def test_preview_cap_and_expiry_do_not_claim_global_coverage(tmp_path):
    store, a, _ = _fixture(tmp_path)
    paths = [f"src/file-{i:03}.py" for i in range(LEASE_PREVIEW_LIMIT + 10)]
    result = store.claim(owner="agent-a", root=a, paths=paths)
    assert result["success"] is True
    with closing(sqlite3.connect(store.path)) as conn:
        conn.execute("UPDATE leases SET expires_at=? WHERE path=?", (time.time() - 10, paths[0]))
        conn.commit()
    preview = store.preview_physical(a)
    assert preview["capped"] is True and preview["complete"] is False
    assert preview["checked_rows"] == preview["returned_count"] == LEASE_PREVIEW_LIMIT
    assert all(row["path"] != paths[0] and row["expires_at"] > preview["observed_at"]
               for row in preview["leases"])
    assert "total" not in preview


def test_malformed_or_oversized_metadata_is_partial_not_fake_empty(tmp_path):
    store, a, b = _fixture(tmp_path)
    result = store.claim(owner="agent-a", root=a, paths=["src/a.py", "src/b.py"])
    assert result["success"] is True
    with closing(sqlite3.connect(store.path)) as conn:
        conn.execute("UPDATE leases SET owner=? WHERE path=?", ("x" * 257, "src/a.py"))
        conn.commit()
    preview = store.preview_physical(a)
    assert preview["complete"] is False and preview["invalid_count"] == 1
    assert preview["checked_rows"] == 2 and preview["returned_count"] == 1
    assert preview["leases"][0]["path"] == "src/b.py"
    empty = store.preview_physical(b)
    assert empty["complete"] is True and empty["leases"] == [] and empty["checked_rows"] == 0


def test_unavailable_database_and_invalid_scope_never_return_fake_empty(tmp_path, monkeypatch):
    store, a, _ = _fixture(tmp_path)
    with pytest.raises(ValueError):
        store.preview_physical("relative")
    with pytest.raises(ValueError):
        store.preview_physical(a, limit=26)
    called = []

    def interrupted(*args, **kwargs):
        called.append(kwargs)
        raise sqlite3.DatabaseError("Synthetic bounded read interruption")

    monkeypatch.setattr(leases, "readonly_sqlite_connection", interrupted)
    with pytest.raises(sqlite3.DatabaseError):
        store.preview_physical(a)
    assert called == [{"timeout_seconds": 0.5, "max_vm_steps": 250_000}]
