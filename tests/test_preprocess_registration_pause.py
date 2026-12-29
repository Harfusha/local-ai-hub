from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_registration_aliases_share_canonical_project_identity(tmp_path):
    root = tmp_path / "project"
    nested = tmp_path / "nested"
    root.mkdir()
    nested.mkdir()
    alias = nested / ".." / root.name
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                                "require_project_markers": False}}
    rag = SimpleNamespace(workspace_id=lambda path: str(path))
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    pre = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    pre.enabled = True
    try:
        assert pre.register(str(root))["success"]
        assert pre.register(str(alias))["success"]
        with closing(pre._connect()) as con:
            rows = con.execute("SELECT root FROM projects").fetchall()
        assert [row[0] for row in rows] == [str(root.resolve())]
    finally:
        pre.close()


def test_automatic_registration_does_not_resume_paused_project(tmp_path, monkeypatch):
    root = tmp_path / 'project'
    root.mkdir()
    (root / 'main.py').write_text('value = 1\n', encoding='utf-8')
    config = {'server': {'state_dir': str(tmp_path / 'state')},
              'preprocessing': {'enabled': False, 'fs_watcher_enabled': False,
                                'require_project_markers': False}}
    rag = SimpleNamespace(workspace_id=lambda path: str(path))
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    pre = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    # Exercise durable registration without starting background workers.
    pre.enabled = True
    try:
        assert pre.register(str(root))["success"]
        pre.pause(str(root))
        rebalances = []
        monkeypatch.setattr(pre, '_rebalance_processing_slots', lambda *args, **kwargs: rebalances.append(1))
        assert pre.register(str(root), source="tool-agent")["success"]
        assert not rebalances
        with closing(pre._connect()) as con:
            assert tuple(con.execute('SELECT paused,status FROM projects WHERE root=?',
                                     (str(root),)).fetchone()) == (1, 'paused')
        # Discovery must not demote an explicitly registered project to a
        # discovered worktree, which has different scheduling dependencies.
        monkeypatch.setattr(pre, '_related_worktrees', lambda _root: [str(root)])
        pre._register_discovered_worktrees(str(tmp_path))
        with closing(pre._connect()) as con:
            assert con.execute('SELECT registration_source FROM projects WHERE root=?',
                               (str(root),)).fetchone()[0] == 'agent'
        pre.resume(str(root))
        with closing(pre._connect()) as con:
            assert tuple(con.execute('SELECT paused,status FROM projects WHERE root=?',
                                     (str(root),)).fetchone()) == (0, 'queued')
        assert rebalances == [1]  # Explicit resume may rebalance.
        rebalances.clear()
        # Ordinary registration must not hide a failure or a dependency wait
        # while the original retry deadline still applies.
        for state in ('waiting', 'error'):
            with closing(pre._connect()) as con, con:
                con.execute("UPDATE projects SET status=?,retry_after=12345,next_check_at=12345,"
                            "registration_source='worktree-discovery' WHERE root=?",
                            (state, str(root)))
            assert pre.register(str(root), source='tool-agent')['success']
            with closing(pre._connect()) as con:
                assert tuple(con.execute('SELECT status,retry_after,next_check_at,registration_source FROM projects WHERE root=?',
                                         (str(root),)).fetchone()) == (state, 12345, 12345, 'worktree-discovery')
        assert not rebalances
    finally:
        pre.close()
