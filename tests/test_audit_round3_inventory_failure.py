import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess_inventory import PreprocessInventoryMixin
from local_ai_hub.preprocess_registry import PreprocessRegistryMixin
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize(
    ("failure", "kind"),
    [(PermissionError("private detail"), "permission_denied"),
     (FileNotFoundError("private detail"), "file_missing"),
     (OSError("private detail"), "io_error"),
     (ValueError("private detail"), "unexpected_error")],
)
def test_inventory_failure_parks_with_safe_diagnostics(tmp_path, monkeypatch, failure, kind):
    from local_ai_hub import preprocess_status

    path = tmp_path / "private_name.py"
    path.write_text("value = 1", encoding="utf-8")
    tools = RepositoryTools({})
    monkeypatch.setattr(tools, "_root", lambda root: Path(root))
    monkeypatch.setattr(tools, "_iter_files_with_stat", lambda *a, **k: [(path, path.stat())])

    def fail_read(*args, **kwargs):
        raise failure

    monkeypatch.setattr(tools, "_read_snapshot", fail_read)
    inventory = tools.file_inventory(str(tmp_path))
    assert inventory["complete"] is False
    assert inventory["inventory_status"]["reasons"] == ["inventory_error"]
    assert inventory["inventory_status"]["failure_counts"] == {kind: 1}
    assert "private detail" not in str(inventory)

    db_path = tmp_path / "state.sqlite"
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("CREATE TABLE projects (root TEXT, inventory_request_generation INTEGER, "
                   "inventory_completed_generation INTEGER, inventory_content_recheck_generation INTEGER, "
                   "force_refresh INTEGER, stats_json TEXT)")
        db.execute("INSERT INTO projects VALUES (?, 1, 0, 0, 0, '{}')", (str(tmp_path),))
        db.commit()

    def connect():
        db = sqlite3.connect(db_path)
        db.row_factory = sqlite3.Row
        return db

    worker = PreprocessInventoryMixin()
    worker._connect = connect
    worker._db_lock = threading.RLock()
    worker._dirty_lock = threading.RLock()
    worker._pending_inventory_requests = {}
    worker._defer_missing_project_root = lambda root: False
    worker._wait_for_parent_preprocessing = lambda root: False
    worker._consume_dirty_paths = lambda root: set()
    worker._project_config_context = lambda root: (None, SimpleNamespace(
        settings=object(), root=root, config_digest="a" * 64,
        resolution=SimpleNamespace(error_codes=()), config_is_current=lambda: True,
    ))
    worker.repo_tools = SimpleNamespace(file_inventory=lambda *a, **k: inventory)
    status = {}
    worker._set_project = lambda root, **kwargs: status.update(kwargs)
    monkeypatch.setattr(preprocess_status, "_metadata_only_worktree_alias", lambda root: False)

    assert worker._step_inventory({"root": str(tmp_path)}) is False
    assert status["status"] == "waiting"
    assert status["retry_after"] == status["next_check_at"]
    assert (status["retry_after"] > 0) == (kind in {"file_missing", "io_error"})
    assert status["last_error"] == f"inventory_incomplete:inventory_error;failures={kind}:1"
    assert "private_name" not in str(status)
    assert "private detail" not in str(status)
    assert str(tmp_path) not in str(status)

    inventory["inventory_status"] = {"reasons": ["oversized_file", "inventory_error"]}
    status.clear()
    assert worker._step_inventory({"root": str(tmp_path)}) is False
    assert status["status"] == "waiting"
    assert status["retry_after"] == status["next_check_at"] == 0

    # A size exclusion plus the file bound now requires independently
    # verified pages. An unavailable page must never authorize publication.
    inventory["inventory_status"] = {"reasons": ["oversized_file", "file_limit"]}
    pages = []

    def unavailable(root, *, after_path, page_size):
        pages.append((root, after_path, page_size))
        return {"success": False, "error": "private detail"}

    def write(callback, **kwargs):
        with closing(connect()) as db, db:
            return callback(db)

    worker._write_retry = write
    worker.repo_tools.file_inventory_metadata_page = unavailable
    status.clear()
    assert worker._step_inventory({"root": str(tmp_path)}) is False
    assert pages == [(str(tmp_path), "", 256)]
    assert status["status"] == "error" and status["phase"] == "inventory"
    assert status["retry_after"] == status["next_check_at"] > 0
    assert status["last_error"] == "inventory_incomplete:page_unavailable"
