import sqlite3
from contextlib import closing
from pathlib import Path

from local_ai_hub.preprocess_registry import PreprocessRegistryMixin


class _Registry(PreprocessRegistryMixin):
    def __init__(self, connection, dirty=False):
        self.connection = connection
        self.dirty = dirty

    def _read_connection(self):
        return self.connection

    def _dirty_paths_pending(self, _root):
        return self.dirty


def _registry(status="complete", phase="complete", force_refresh=0, inventory="inv", structure="struct", dirty=False):
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(
        "CREATE TABLE projects(root TEXT, status TEXT, phase TEXT, force_refresh INTEGER, inventory_hash TEXT, structural_hash TEXT)"
    )
    connection.execute(
        "INSERT INTO projects VALUES('parent', ?, ?, ?, ?, ?)",
        (status, phase, force_refresh, inventory, structure),
    )
    return _Registry(connection, dirty)


def test_parent_snapshot_gate_rejects_incomplete_or_unknown_state():
    registries = (
        _registry(status="running"),
        _registry(phase="inventory"),
        _registry(force_refresh=1),
        _registry(inventory=None),
        _registry(structure=None),
        _registry(dirty=True),
    )
    try:
        for registry in registries:
            assert registry._parent_snapshot_is_current("parent") is False
    finally:
        for registry in registries:
            registry.connection.close()


def test_parent_snapshot_gate_accepts_complete_current_state():
    registry = _registry()
    try:
        assert registry._parent_snapshot_is_current("parent") is True
    finally:
        registry.connection.close()


def test_parent_snapshot_gate_fails_closed_when_project_is_missing():
    registry = _registry()
    try:
        registry.connection.execute("DELETE FROM projects")
        assert registry._parent_snapshot_is_current("parent") is False
    finally:
        registry.connection.close()


class _Storage:
    def _set_project(self, root, *, actor_priority=None, **values):
        columns = ",".join(f"{key}=?" for key in values)
        self._write_retry(lambda con: con.execute(
            f"UPDATE projects SET {columns} WHERE root=?", (*values.values(), root),
        ))


class _WakeRegistry(PreprocessRegistryMixin, _Storage):
    def __init__(self, db_path, siblings):
        self.db_path = Path(db_path)
        self.siblings = siblings
        self.woken = False

    def _read_connection(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _write_retry(self, operation):
        with closing(sqlite3.connect(self.db_path)) as connection:
            result = operation(connection)
            connection.commit()
            return result

    def _related_worktrees(self, _root):
        return self.siblings

    def _dirty_paths_pending(self, _root):
        return False

    def _wake_all(self):
        self.woken = True


def test_parent_completion_wakes_discovered_worktrees(tmp_path):
    parent = tmp_path / "main"
    child = tmp_path / "linked"
    parent.mkdir()
    child.mkdir()
    (parent / ".git").mkdir()
    db_path = tmp_path / "preprocess.sqlite3"
    with closing(sqlite3.connect(db_path)) as connection:
        connection.execute(
            "CREATE TABLE projects(root TEXT PRIMARY KEY, status TEXT, phase TEXT, "
            "force_refresh INTEGER, inventory_hash TEXT, structural_hash TEXT, "
            "next_check_at REAL, updated_at REAL, paused INTEGER, registration_source TEXT)"
        )
        connection.executemany(
            "INSERT INTO projects(root,status,phase,force_refresh,inventory_hash,structural_hash,paused,registration_source) "
            "VALUES(?,?,?,?,?,?,?,?)",
            [
                (str(parent), "running", "diagnostics", 0, "inv", "struct", 0, "agent"),
                (str(child), "waiting", "inventory", 0, None, None, 0, "worktree-discovery"),
            ],
        )
        connection.commit()
    registry = _WakeRegistry(db_path, [str(child)])

    registry._set_project(str(parent), status="complete", phase="complete")

    with closing(sqlite3.connect(db_path)) as connection:
        child_status = connection.execute(
            "SELECT status FROM projects WHERE root=?", (str(child),),
        ).fetchone()[0]
    assert child_status == "queued"
    assert registry.woken is True
