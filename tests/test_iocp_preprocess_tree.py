from pathlib import Path
from types import SimpleNamespace

from local_ai_hub.iocp_preprocess_tree import IOCPPreprocessTree


def test_native_tree_excludes_state_and_delivers_source_events(tmp_path):
    import sys
    from threading import Event

    import pytest

    if sys.platform != "win32":
        pytest.skip("Windows IOCP integration")
    root = tmp_path / "project"
    state, source = root / "state", root / "src"
    state.mkdir(parents=True)
    source.mkdir()
    ready, changed = Event(), Event()
    losses = []

    def receive(event):
        if event.action == "watcher_rearmed":
            ready.set()
        elif event.action in {"watcher_error", "rescan_required"}:
            losses.append(event.action)
        elif Path(event.path).is_relative_to(source):
            changed.set()

    tree = IOCPPreprocessTree(str(root), str(state), receive)
    try:
        tree.start()
        assert ready.wait(5)
        for index in range(64):
            (state / "runtime.db").write_text(str(index), encoding="utf-8")
        (source / "module.py").write_text("value = 1\\n", encoding="utf-8")
        assert changed.wait(5)
        assert not losses
    finally:
        tree.stop()


def test_observer_selects_split_tree_only_for_its_managed_state(tmp_path, monkeypatch):
    from local_ai_hub import iocp_file_watcher
    from local_ai_hub.preprocess_scheduler import _IOCPPreprocessObserver

    root = tmp_path / "hub"
    state = root / "state"
    state.mkdir(parents=True)
    (root / "src").mkdir()
    (root / ".git").mkdir()
    factory = FakeWatchers()
    monkeypatch.setattr(iocp_file_watcher, "IOCPFileWatcher", factory)
    handler = SimpleNamespace(
        _preprocessor=SimpleNamespace(state_dir=state, repo_tools=SimpleNamespace(ignore_dirs={".git"})),
        on_events_lost=lambda event: None,
        on_any_event=lambda event: None,
    )
    observer = _IOCPPreprocessObserver()
    watch = observer.schedule(handler, str(root), recursive=True)
    try:
        assert observer.covers(str(root))
        assert isinstance(watch.watcher, IOCPPreprocessTree)
        assert {w.directory for w in factory.instances} == {root.resolve(), (root / "src").resolve()}
        (root / "new").mkdir()
        observer.refresh(str(root))
        assert observer.covers(str(root))
        assert (root / "new").resolve() in {w.directory for w in factory.instances}
    finally:
        observer.unschedule(watch)


class FakeWatchers:
    def __init__(self):
        self.instances = []
        self.auto_arm = True
        self.fail_paths = set()

    def __call__(self, directory, *, recursive, callback, notify_initial_arm, queue_events):
        assert notify_initial_arm
        assert not queue_events
        watcher = FakeWatcher(Path(directory).resolve(), recursive, callback, self)
        self.instances.append(watcher)
        return watcher


class FakeWatcher:
    def __init__(self, directory, recursive, callback, factory):
        self.directory = directory
        self.recursive = recursive
        self.callback = callback
        self.factory = factory
        self.started = False
        self.stopped = False

    def start(self):
        if self.directory in self.factory.fail_paths:
            raise OSError("watch unavailable")
        self.started = True
        if self.factory.auto_arm:
            self.arm()

    def arm(self):
        self.callback(SimpleNamespace(action="watcher_rearmed", path=str(self.directory)))

    def stop(self):
        self.stopped = True


def test_tree_watches_root_and_children_but_excludes_managed_state(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "src").mkdir()
    (root / "docs").mkdir()
    (root / ".state").mkdir()
    (root / "src" / "nested").mkdir()
    factory = FakeWatchers()
    received = []
    tree = IOCPPreprocessTree(str(root), str(root / ".state"), received.append, watcher_factory=factory)
    try:
        tree.start()
        assert tree.is_ready()
        watches = {watch.directory: watch for watch in factory.instances}
        assert set(watches) == {root.resolve(), (root / "src").resolve(), (root / "docs").resolve()}
        assert not watches[root.resolve()].recursive
        assert watches[(root / "src").resolve()].recursive
        assert watches[(root / "docs").resolve()].recursive
        event = SimpleNamespace(action="modified", path=str(root / "README.md"))
        watches[root.resolve()].callback(event)
        assert received[-1] is event
    finally:
        tree.stop()
    assert all(watch.stopped for watch in factory.instances)
    assert not tree.is_ready()


def test_refresh_adds_and_removes_child_watches(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    old = root / "old"
    old.mkdir()
    factory = FakeWatchers()
    tree = IOCPPreprocessTree(str(root), str(root / ".state"), lambda event: None, watcher_factory=factory)
    try:
        tree.start()
        old_watch = next(w for w in factory.instances if w.directory == old.resolve())
        old.rmdir()
        (root / "new").mkdir()
        (root / ".state").mkdir()
        tree.refresh()
        assert old_watch.stopped
        new_watch = next(w for w in factory.instances if w.directory == (root / "new").resolve())
        assert new_watch.started and new_watch.recursive
        assert not any(w.directory == (root / ".state").resolve() for w in factory.instances)
        assert tree.is_ready()
    finally:
        tree.stop()


def test_tree_requires_all_watches_to_arm_and_fails_closed_on_child_failure(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    child = root / "src"
    child.mkdir()
    factory = FakeWatchers()
    factory.auto_arm = False
    tree = IOCPPreprocessTree(str(root), str(root / ".state"), lambda event: None, watcher_factory=factory)
    try:
        tree.start()
        assert not tree.is_ready()
        for watch in factory.instances:
            watch.arm()
        assert tree.is_ready()
        missing = root / "missing"
        missing.mkdir()
        factory.fail_paths.add(missing.resolve())
        tree.refresh()
        assert not tree.is_ready()
    finally:
        tree.stop()
