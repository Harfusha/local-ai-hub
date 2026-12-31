from contextlib import closing
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_indexes import PreprocessIndexesMixin
from local_ai_hub.repo_tools import RepositoryTools


def test_registry_repair_preserves_excluded_project_data(tmp_path, monkeypatch):
    root = tmp_path / "excluded"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    prep = ProjectPreprocessor(config, services=MagicMock(), rag=rag, scheduler=MagicMock(),
                               runtime=MagicMock(), repo_tools=RepositoryTools(config))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        resolved = str(root.resolve())
        with closing(prep._connect()) as con:
            con.execute("INSERT INTO source_index(root,path,content_hash,text,updated_at) VALUES(?,?,?,?,?)",
                        (resolved, "file.py", "hash", "preserved", 1.0))
            con.commit()
        monkeypatch.setattr(prep, "_is_internal_root", lambda path: path == resolved)
        prep._repair_registry()
        with closing(prep._connect()) as con:
            assert con.execute("SELECT text FROM source_index WHERE root=?", (resolved,)).fetchone()[0] == "preserved"
            row = con.execute("SELECT status,paused,last_error FROM projects WHERE root=?", (resolved,)).fetchone()
            assert tuple(row) == ("paused", 1, "project_root_policy_excluded")
    finally:
        prep.close()


def test_inflight_checkpoint_cannot_clear_operator_pause(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    prep = ProjectPreprocessor(config, services=MagicMock(), rag=rag, scheduler=MagicMock(),
                               runtime=MagicMock(), repo_tools=RepositoryTools(config))
    prep.enabled = True
    prep.register(str(root))
    prep._set_project(str(root), status="running", phase="files")
    prep.pause(str(root))

    # A worker already inside a step may still commit progress or a failure.
    prep._set_project(str(root), status="complete", phase="complete")
    prep._set_project(str(root), status="error", paused=False, last_error="synthetic")
    with closing(prep._connect()) as con:
        row = con.execute("SELECT status,paused FROM projects WHERE root=?", (str(root.resolve()),)).fetchone()
        assert tuple(row) == ("paused", 1)
        con.execute("UPDATE projects SET status='running' WHERE root=?", (str(root.resolve()),))
        con.commit()

    prep._repair_registry()
    with closing(prep._connect()) as con:
        row = con.execute("SELECT status,paused FROM projects WHERE root=?", (str(root.resolve()),)).fetchone()
        assert tuple(row) == ("paused", 1)

    prep.resume(str(root))
    with closing(prep._connect()) as con:
        row = con.execute("SELECT status,paused FROM projects WHERE root=?", (str(root.resolve()),)).fetchone()
        assert tuple(row) == ("queued", 0)


def test_pause_between_selection_and_phase_claim_prevents_new_work(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    prep = ProjectPreprocessor(config, services=MagicMock(), rag=rag, scheduler=MagicMock(),
                               runtime=MagicMock(), repo_tools=RepositoryTools(config))
    prep.enabled = True
    prep.register(str(root))
    prep._set_project(str(root), status="queued", phase="inventory")
    selected = dict(prep._project_row(str(root)))
    monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
    calls = []

    def pause_before_claim():
        prep.pause(str(root))
        return False

    monkeypatch.setattr(prep, "_yield", pause_before_claim)
    monkeypatch.setattr(prep, "_step_inventory", lambda row: calls.append(row) or True)
    assert prep._step(selected) is False
    assert calls == []
    assert prep._project_row(str(root))["status"] == "paused"

    prep.resume(str(root))
    monkeypatch.setattr(prep, "_yield", lambda: False)
    assert prep._step(dict(prep._project_row(str(root)))) is True
    assert len(calls) == 1


def test_paused_parent_cannot_release_discovered_worktree(tmp_path, monkeypatch):
    parent, child = tmp_path / "parent", tmp_path / "child"
    parent.mkdir()
    child.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    prep = ProjectPreprocessor(config, services=MagicMock(), rag=rag, scheduler=MagicMock(),
                               runtime=MagicMock(), repo_tools=RepositoryTools(config))
    prep.enabled = True
    prep.register(str(parent))
    prep.register(str(child))
    monkeypatch.setattr(prep, "_parent_snapshot_is_current", lambda root: True)
    monkeypatch.setattr(prep, "_related_worktrees", lambda root: [str(child)])
    with closing(prep._connect()) as con:
        con.execute("UPDATE projects SET status='complete',phase='complete' WHERE root=?", (str(parent),))
        con.execute("UPDATE projects SET status='waiting',registration_source='worktree-discovery' WHERE root=?", (str(child),))
        con.commit()
    prep.pause(str(parent))
    prep._wake_discovered_worktrees(str(parent))
    with closing(prep._connect()) as con:
        assert con.execute("SELECT status FROM projects WHERE root=?", (str(child),)).fetchone()[0] == "waiting"
        con.execute("UPDATE projects SET status='complete',paused=0 WHERE root=?", (str(parent),))
        con.commit()
    prep._wake_discovered_worktrees(str(parent))
    with closing(prep._connect()) as con:
        assert con.execute("SELECT status FROM projects WHERE root=?", (str(child),)).fetchone()[0] == "queued"


def test_inventory_finishing_after_pause_keeps_project_paused(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "example.py").write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    repo = RepositoryTools(config)
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    prep = ProjectPreprocessor(config, services=MagicMock(), rag=rag, scheduler=MagicMock(),
                               runtime=MagicMock(), repo_tools=repo)
    prep.enabled = True
    prep.register(str(root))
    prep._yield = lambda: False
    inventory = repo.file_inventory

    def pause_after_scan(*args, **kwargs):
        result = inventory(*args, **kwargs)
        prep.pause(str(root))
        return result

    repo.file_inventory = pause_after_scan
    with closing(prep._connect()) as con:
        initial = dict(con.execute("SELECT * FROM projects WHERE root=?", (str(root),)).fetchone())
    assert prep._step_inventory(initial)
    with closing(prep._connect()) as con:
        row = con.execute("SELECT status,paused,phase FROM projects WHERE root=?", (str(root),)).fetchone()
        assert tuple(row) == ("paused", 1, "hash")


def test_optional_index_recovery_leaves_paused_projects_alone(tmp_path):
    db = tmp_path / "state.sqlite3"

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    with closing(connect()) as con:
        con.executescript("""
            CREATE TABLE projects(root TEXT PRIMARY KEY, phase TEXT, status TEXT, paused INT,
                retry_after REAL, next_check_at REAL, updated_at REAL);
            CREATE TABLE external_index_state(root TEXT, backend TEXT, status TEXT);
            INSERT INTO projects VALUES ('paused','complete','paused',1,0,0,0),
                                        ('active','complete','complete',0,0,0,0),
                                        ('other','complete','complete',0,0,0,0);
            INSERT INTO external_index_state VALUES ('paused','paused-backend','unavailable'),
                                                    ('active','serena','unavailable'),
                                                    ('other','serena','degraded');
        """)
    worker = PreprocessIndexesMixin()
    worker._db_lock = threading.Lock()
    worker._connect = connect
    checked = []
    worker.external_tools = SimpleNamespace(backend_available=lambda backend: checked.append(backend) or True)
    worker._requeue_available_external_indexes()
    with closing(connect()) as con:
        rows = [tuple(row) for row in con.execute("SELECT root,phase,status FROM projects ORDER BY root")]
    assert rows == [("active", "serena_optional", "waiting"), ("other", "serena_optional", "waiting"),
                    ("paused", "complete", "paused")]
    assert checked == ["serena"]
