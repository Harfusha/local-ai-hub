from threading import Event, RLock
import sqlite3

from local_ai_hub.preprocess_registry import PreprocessRegistryMixin
from local_ai_hub.preprocess_scheduler import PreprocessSchedulerMixin


class WatchAdmission(PreprocessRegistryMixin, PreprocessSchedulerMixin):
    def __init__(self):
        self._dirty_lock = RLock()
        self._cpu_wakeup = Event()
        self._missed_watch_events = {}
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


def test_watch_database_failure_defers_reconciliation():
    prep = WatchAdmission()
    prep._background_work_allowed = lambda: True
    prep._db_lock = RLock()

    def unavailable():
        raise sqlite3.OperationalError("busy")

    prep._connect = unavailable
    assert not prep.notify_path_changed("repo/file.py", root_hint="repo")
    assert not prep._watcher_covers("repo")
