from __future__ import annotations

import hashlib
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_registry import PreprocessRegistryMixin
from local_ai_hub.repo_tools import RepositoryTools


class _Rag:
    def workspace_id(self, _root: str) -> str:
        return "parent-gate-test"


class _Scheduler:
    def background_allowed(self) -> bool:
        return True

    def foreground_busy(self) -> bool:
        return False


class _Registry(PreprocessRegistryMixin):
    def __init__(self, connection: sqlite3.Connection, dirty: bool = False) -> None:
        self.connection = connection
        self.dirty = dirty

    def _read_connection(self) -> sqlite3.Connection:
        return self.connection

    def _dirty_paths_pending(self, _root: str) -> bool:
        return self.dirty


def _registry(**overrides: object) -> _Registry:
    values = {
        "status": "complete",
        "phase": "complete",
        "paused": 0,
        "force_refresh": 0,
        "last_complete_at": 1,
        "inventory_hash": "inventory",
        "structural_hash": "structure",
    }
    values.update(overrides)
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(
        "CREATE TABLE projects(root TEXT, status TEXT, phase TEXT, paused INTEGER, "
        "force_refresh INTEGER, last_complete_at REAL, inventory_hash TEXT, structural_hash TEXT)"
    )
    connection.execute(
        "INSERT INTO projects VALUES('parent', ?, ?, ?, ?, ?, ?, ?)",
        tuple(values[key] for key in (
            "status", "phase", "paused", "force_refresh", "last_complete_at",
            "inventory_hash", "structural_hash",
        )),
    )
    return _Registry(connection, bool(overrides.get("dirty", False)))


def test_parent_snapshot_gate_rejects_incomplete_or_unknown_state() -> None:
    registries = (
        _registry(status="running"),
        _registry(phase="inventory"),
        _registry(paused=1),
        _registry(force_refresh=1),
        _registry(last_complete_at=0),
        _registry(inventory_hash=None),
        _registry(structural_hash=None),
        _registry(dirty=True),
    )
    try:
        assert all(not registry._parent_snapshot_is_current("parent") for registry in registries)
    finally:
        for registry in registries:
            registry.connection.close()


def test_parent_snapshot_gate_accepts_complete_current_state() -> None:
    registry = _registry()
    try:
        assert registry._parent_snapshot_is_current("parent") is True
    finally:
        registry.connection.close()


def test_parent_snapshot_gate_fails_closed_when_project_is_missing() -> None:
    registry = _registry()
    try:
        registry.connection.execute("DELETE FROM projects")
        assert registry._parent_snapshot_is_current("parent") is False
    finally:
        registry.connection.close()


def test_linked_worktree_waits_for_current_parent_and_retries_after_delay(tmp_path: Path, monkeypatch) -> None:
    parent = tmp_path / "parent"
    parent.mkdir()
    source = parent / "module.py"
    source.write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(parent)], check=True)
    subprocess.run(["git", "-C", str(parent), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(parent), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(parent), "add", "module.py"], check=True)
    subprocess.run(["git", "-C", str(parent), "commit", "--quiet", "-m", "snapshot"], check=True)
    child = tmp_path / "worktrees" / "feature"
    child.parent.mkdir()
    subprocess.run(["git", "-C", str(parent), "worktree", "add", "--quiet", "--detach", str(child), "HEAD"], check=True)

    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": True}}
    repo_tools = RepositoryTools(config)
    pre = ProjectPreprocessor(config, None, _Rag(), _Scheduler(), None, repo_tools)
    parent_root, child_root = pre._root(str(parent)), pre._root(str(child))
    now = time.time()
    with closing(pre._connect()) as con:
        con.execute(
            """INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at)
               VALUES(?, 'parent-gate-test', 'running', 'inventory', ?, ?)""",
            (parent_root, now, now),
        )
        con.execute(
            """INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at)
               VALUES(?, 'parent-gate-test', 'queued', 'inventory', ?, ?)""",
            (child_root, now, now),
        )
        con.commit()

    try:
        assert pre._linked_worktree_parent(child_root) == parent_root
        monkeypatch.setattr(pre.repo_tools, "file_inventory", lambda *_a, **_kw: pytest.fail("inventory ran before parent completion"))
        assert pre._step_inventory({"root": child_root, "generation": 0}) is True
        with closing(pre._connect()) as con:
            child_row = con.execute("SELECT status,retry_after FROM projects WHERE root=?", (child_root,)).fetchone()
        assert child_row["status"] == "waiting"
        assert child_row["retry_after"] > time.time()
        selected = pre._next_cpu_project()
        assert selected is None or selected["root"] != child_root

        # A parent that remains blocked must not hold the worktree forever.
        with closing(pre._connect()) as con, con:
            con.execute("UPDATE projects SET registered_at=?,retry_after=0 WHERE root=?", (now - 60, child_root))
        with monkeypatch.context() as independent:
            independent.setattr(pre, "_seed_from_parent", lambda *_: pytest.fail("stale parent was reused"))
            independent.setattr(pre, "_project_config_context", lambda _: (
                _ for _ in ()).throw(RuntimeError("independent inventory reached")))
            with pytest.raises(RuntimeError, match="independent inventory reached"):
                pre._step_inventory({"root": child_root, "generation": 0})

        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        stat = source.stat()
        with closing(pre._connect()) as con:
            con.execute(
                """UPDATE projects SET status='complete',phase='complete',last_complete_at=?,
                   inventory_hash='inventory',structural_hash='structure' WHERE root=?""",
                (time.time(), parent_root),
            )
            con.execute(
                """INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at)
                   VALUES(?,?,?,?,?,0,1,?)""",
                (parent_root, "module.py", digest, stat.st_size, stat.st_mtime_ns, time.time()),
            )
            con.execute(
                "UPDATE projects SET status='waiting',retry_after=0,next_check_at=0 WHERE root=?",
                (child_root,),
            )
            con.commit()
        with pytest.raises(RuntimeError, match="parent gate passed"):
            monkeypatch.setattr(
                pre, "_project_config_context",
                lambda _root: (_ for _ in ()).throw(RuntimeError("parent gate passed")),
            )
            pre._step_inventory({"root": child_root, "generation": 0})
        with closing(pre._connect()) as con:
            inherited = con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path='module.py'", (child_root,)).fetchone()
        assert inherited["content_hash"] == digest
    finally:
        pre.close()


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

    def _project_row(self, _root):
        return None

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


def test_parent_completion_wakes_only_unpaused_discovered_worktrees(tmp_path: Path) -> None:
    parent = tmp_path / "main"
    child = tmp_path / "linked"
    paused_child = tmp_path / "paused"
    for path in (parent, child, paused_child):
        path.mkdir()
    (parent / ".git").mkdir()
    db_path = tmp_path / "preprocess.sqlite3"
    with closing(sqlite3.connect(db_path)) as connection:
        connection.execute(
            "CREATE TABLE projects(root TEXT PRIMARY KEY, status TEXT, phase TEXT, force_refresh INTEGER, "
            "paused INTEGER, last_complete_at REAL, inventory_hash TEXT, structural_hash TEXT, "
            "next_check_at REAL, updated_at REAL, registration_source TEXT)"
        )
        connection.executemany(
            "INSERT INTO projects(root,status,phase,force_refresh,paused,last_complete_at,"
            "inventory_hash,structural_hash,registration_source) VALUES(?,?,?,?,?,?,?,?,?)",
            [
                (str(parent), "running", "diagnostics", 0, 0, 1, "inv", "struct", "agent"),
                (str(child), "waiting", "inventory", 0, 0, 0, None, None, "worktree-discovery"),
                (str(paused_child), "waiting", "inventory", 0, 1, 0, None, None, "worktree-discovery"),
            ],
        )
        connection.commit()
    registry = _WakeRegistry(db_path, [str(child), str(paused_child)])

    registry._set_project(str(parent), status="complete", phase="complete", last_complete_at=1)

    with closing(sqlite3.connect(db_path)) as connection:
        states = dict(connection.execute("SELECT root,status FROM projects"))
    assert states[str(child)] == "queued"
    assert states[str(paused_child)] == "waiting"
    assert registry.woken is True
