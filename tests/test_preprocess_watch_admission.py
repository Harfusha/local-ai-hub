from threading import Event, RLock
import sqlite3

from local_ai_hub.preprocess_registry import PreprocessRegistryMixin
from local_ai_hub.preprocess_scheduler import PreprocessSchedulerMixin


class WatchAdmission(PreprocessRegistryMixin, PreprocessSchedulerMixin):
    def __init__(self):
        self._dirty_lock = RLock()
        self._cpu_wakeup = Event()
        self._missed_watch_events = {}
        self._missed_watch_content = set()
        self._watcher_active = True
        self._watched_roots = frozenset({"repo"})

    def _background_work_allowed(self):
        return False


def test_admission_change_during_dispatch_invalidates_watch_coverage():
    prep = WatchAdmission()
    assert prep._watcher_covers("repo")
    assert not prep.notify_path_changed("repo/file.py", root_hint="repo")
    assert not prep._watcher_covers("repo")
    assert not prep.notify_directory_changed("repo", ["repo/src"])
    assert prep._missed_watch_events == {"repo": 2}


def test_closed_admission_ignores_only_unambiguous_metadata_events(tmp_path):
    from types import SimpleNamespace

    prep = WatchAdmission()
    prep.repo_tools = SimpleNamespace(ignore_dirs={".serena", ".local-ai-hub"})
    repo = tmp_path / ".serena" / "repo"
    root = str(repo)
    metadata = str(repo / ".SERENA" / "nested")
    state = str(repo / ".local-ai-hub")
    assert not prep.notify_path_changed(str(repo / ".local-ai-hub" / "state.json"), root_hint=root)
    assert not prep.notify_directory_changed(root, [metadata, state])
    assert not prep._missed_watch_events and not prep._missed_watch_content

    # A move across the boundary, an ambiguous path and a lost event still count.
    assert not prep.notify_directory_changed(root, [metadata, str(repo / "src")])
    assert not prep.notify_path_changed(str(repo / ".serena" / ".." / "src.py"), root_hint=root)
    assert not prep.notify_directory_changed(root, [])
    assert not prep.notify_path_changed(str(repo / "file.py"), root_hint=root)
    assert prep._missed_watch_events == {root: 4}
    assert prep._missed_watch_content == {root}


def test_watch_revision_changes_without_ingest_cache(tmp_path):
    root = str(tmp_path.resolve())
    prep = WatchAdmission()
    prep._background_work_allowed = lambda: True
    prep._connect = lambda: _project_connection(root)
    prep._db_lock = prep._hash_git_maps_lock = RLock()
    prep._dirty_paths, prep._watch_revisions, prep._hash_git_maps = {}, {}, {}
    prep.ingest_cache = None
    prep._watch_relevant = lambda base, path: "file.py"
    prep.fast_update_file = lambda *args: None
    assert prep.notify_path_changed(str(tmp_path / "file.py"), root_hint=root, fast_path=True)
    assert prep.notify_path_changed(str(tmp_path / "file.py"), root_hint=root, fast_path=True)
    assert prep._watch_revisions[root] == 2


def _project_connection(root):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE projects(root TEXT, paused INTEGER)")
    con.execute("INSERT INTO projects VALUES (?, 0)", (root,))
    return con


def test_policy_race_defers_only_owning_root_and_next_event_still_dispatches(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.project_config import ProjectConfigError

    repo = tmp_path / "repo"
    repo.mkdir()
    root = str(repo.resolve())
    prep = WatchAdmission()
    prep._watched_roots = frozenset({root, "other"})
    prep._background_work_allowed = lambda: True
    prep._connect = lambda: _project_connection(root)
    prep._db_lock = prep._hash_git_maps_lock = RLock()
    prep._dirty_paths, prep._watch_revisions, prep._hash_git_maps = {}, {}, {}
    prep.repo_tools = SimpleNamespace(extensions={".py"}, special_filenames=set(), ignore_dirs=set())
    attempts = []

    def config_context(key):
        attempts.append(key)
        if len(attempts) == 1:
            raise ProjectConfigError("config_changed")
        settings = SimpleNamespace(text_extensions={".custom"})
        return object(), SimpleNamespace(settings=settings)

    prep._project_config_context = config_context
    assert not prep.notify_path_changed(str(tmp_path / "outside.custom"), root_hint=root)
    assert not prep.notify_path_changed(str(repo / "new.custom"), root_hint="other")
    assert not attempts and not prep._missed_watch_events

    assert not prep.notify_path_changed(str(repo / "new.custom"), root_hint=root)
    assert attempts == [root]
    assert not prep._dirty_paths and not prep._watch_revisions
    assert not prep._watcher_covers(root) and prep._watcher_covers("other")
    assert prep._missed_watch_content == {root}
    assert prep._missed_watch_events == {root: 1}

    assert prep.notify_path_changed(str(repo / "later.custom"), root_hint=root)
    assert attempts == [root, root]
    assert prep._dirty_paths == {root: {"later.custom"}}
    assert not prep._watcher_covers(root)  # Only inventory reconciliation can restore coverage.


def test_watch_database_failure_defers_reconciliation():
    prep = WatchAdmission()
    prep._background_work_allowed = lambda: True
    prep._db_lock = RLock()

    def unavailable():
        raise sqlite3.OperationalError("busy")

    prep._connect = unavailable
    assert not prep.notify_path_changed("repo/file.py", root_hint="repo")
    assert not prep._watcher_covers("repo")
