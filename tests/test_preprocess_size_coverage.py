"""Size gaps allow eligible work but prevent a successful project checkpoint."""

import builtins
import io
from contextlib import closing
from pathlib import Path

import pytest

from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_preprocess_behavioral_bindings import indexed_project


@pytest.fixture
def size_gap(indexed_project, monkeypatch):
    root, _, pre, _ = indexed_project
    monkeypatch.setattr(pre, "_yield", lambda: False)
    pre.repo_tools.max_file_bytes = 128
    oversized = root / "a_large.json"
    oversized.write_text('"' + "x" * 128 + '"', encoding="utf-8")

    def guard(original):
        def guarded_open(file, *args, **kwargs):
            if isinstance(file, (str, Path)) and Path(file) == oversized:
                pytest.fail("Oversized JSON must be excluded before opening it")
            return original(file, *args, **kwargs)

        return guarded_open

    for module in (builtins, io):
        monkeypatch.setattr(module, "open", guard(module.open))
    return root, pre, oversized


def test_size_gap_allows_hashing_but_blocks_completion_until_full_inventory(size_gap):
    root, pre, oversized = size_gap
    key = str(root)
    partial = pre.repo_tools.file_inventory(key, include_hashes=False)
    assert partial["success"] and not partial["complete"]
    assert partial["inventory_status"]["reasons"] == ["oversized_file"]
    assert [item["path"] for item in partial["files"]] == ["orders.py"]

    assert pre.register(key)["success"]
    pre._set_project(key, last_complete_at=100.0)
    assert pre._step_inventory(dict(pre._project_row(key)))
    row = dict(pre._project_row(key))
    assert row["phase"] == "hash"
    assert pre._step_hash(row)
    with pre._db_lock, closing(pre._connect()) as con:
        refs = con.execute("SELECT path, content_hash, needs_hash FROM file_refs WHERE root=?", (key,)).fetchall()
    assert len(refs) == 1
    assert refs[0]["path"] == "orders.py"
    assert refs[0]["content_hash"] and not refs[0]["needs_hash"]

    pre._set_project(key, status="complete", phase="complete", last_complete_at=200.0, last_error=None)
    row = pre._project_row(key)
    assert (row["status"], row["phase"]) == ("waiting", "inventory")
    assert row["last_error"] == "inventory_incomplete:oversized_file"
    assert row["last_complete_at"] == 100.0

    oversized.unlink()
    assert pre.refresh(key)["success"]
    assert pre._step_inventory(dict(pre._project_row(key)))
    pre._set_project(key, status="complete", phase="complete", last_complete_at=300.0, last_error=None)
    row = pre._project_row(key)
    assert (row["status"], row["phase"]) == ("complete", "complete")
    assert row["last_complete_at"] == 300.0
    assert row["last_error"] is None


def test_size_gap_with_file_limit_never_completes_project(size_gap):
    root, pre, _ = size_gap
    key = str(root)
    (root / "second.py").write_text("value = 1\n", encoding="utf-8")
    (root / "third.py").write_text("value = 2\n", encoding="utf-8")
    pre.repo_tools.max_files = 2
    partial = pre.repo_tools.file_inventory(key, include_hashes=False)
    assert partial["success"] and not partial["complete"]
    assert set(partial["inventory_status"]["reasons"]) == {"file_limit", "oversized_file"}

    assert pre.register(key)["success"]
    for _ in range(20):
        assert pre._step_inventory(dict(pre._project_row(key)))
        row = pre._project_row(key)
        if row["phase"] == "hash":
            break
    assert row["phase"] == "hash"
    pre._set_project(key, status="complete", phase="complete", last_complete_at=123.0)
    row = pre._project_row(key)
    assert (row["status"], row["phase"]) == ("waiting", "inventory")
    assert row["last_error"] == "inventory_incomplete:oversized_file"


@pytest.mark.parametrize("existing", [True, False])
def test_watcher_size_crossing_does_not_publish_a_deletion_or_hide_a_gap(indexed_project, monkeypatch, existing):
    import json

    root, _, pre, _ = indexed_project
    key = str(root)
    large = root / "payload.py"
    if existing:
        large.write_bytes(b"x = 1")
    monkeypatch.setattr(pre, "_yield", lambda: False)
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
    pre.repo_tools.max_file_bytes = 128
    assert pre.register(key)["success"]
    assert pre._step_inventory(dict(pre._project_row(key)))
    assert pre._step_hash(dict(pre._project_row(key)))
    pre._set_project(key, phase="complete", status="complete", last_complete_at=100.0)

    def payload_ref():
        with closing(pre._connect()) as con:
            row = con.execute("SELECT content_hash,size,mtime_ns FROM file_refs WHERE root=? AND path=?",
                              (key, large.name)).fetchone()
            return tuple(row) if row else None

    before = payload_ref()
    assert bool(before and before[0]) is existing
    large.write_bytes(b"x" * 129)
    small = root / "orders.py"
    small.write_bytes(b"def settle_order(): return False")
    for path in (large, small):
        assert pre.notify_path_changed(str(path), root_hint=key, watcher_event="modified")
    result = pre._step_inventory(dict(pre._project_row(key)))
    row = pre._project_row(key)
    assert payload_ref() == before
    if existing:
        assert not result and row["last_error"] == "inventory_incomplete:oversized_file"
    else:
        assert result and row["phase"] == "hash"
        assert json.loads(row["stats_json"])["inventory_size_gap"] is True


def test_size_gap_does_not_prune_old_refs(size_gap):
    root, pre, _ = size_gap
    key = str(root)
    other = root / "other.py"
    other.write_text("value = 1\n", encoding="utf-8")
    assert pre.register(key)["success"]
    assert pre._step_inventory(dict(pre._project_row(key)))
    other.unlink()
    assert pre.refresh(key)["success"]
    before = dict(pre._project_row(key))
    assert not pre._step_inventory(before)
    after = dict(pre._project_row(key))
    assert after["inventory_completed_generation"] == before["inventory_completed_generation"]
    assert after["last_error"] == "inventory_incomplete:oversized_file"
    with pre._db_lock, closing(pre._connect()) as con:
        assert con.execute("SELECT 1 FROM file_refs WHERE root=? AND path='other.py'", (key,)).fetchone()


def test_scheduler_checks_current_coverage_before_synthesis(size_gap, monkeypatch):
    root, pre, _ = size_gap
    key = str(root)
    assert pre.register(key)["success"]
    assert pre._step_inventory(dict(pre._project_row(key)))
    pre._set_project(key, phase="project", status="queued")
    stale = dict(pre._project_row(key), stats_json="{}")
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
    monkeypatch.setattr(pre, "_step_project", lambda row: pytest.fail("partial project synthesis"))
    assert not pre._step(stale)
    row = pre._project_row(key)
    assert (row["status"], row["phase"]) == ("waiting", "inventory")
    assert row["last_error"] == "inventory_incomplete:oversized_file"
