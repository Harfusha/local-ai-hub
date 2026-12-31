from contextlib import closing
import hashlib
import time
import threading
import sys
import traceback
import sqlite3
from types import ModuleType, SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.rag import RAGStore
from local_ai_hub.preprocess_write_actor import WriteOutcomeUnknown


def test_preprocessing_string_false_does_not_start_workers(tmp_path):
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": "false"},
    }
    prep = ProjectPreprocessor(
        config,
        SimpleNamespace(),
        SimpleNamespace(workspace_id=lambda _: "fixture"),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        None,
        RepositoryTools(config),
    )
    try:
        assert prep.enabled is False
        assert prep._cpu_thread is None
        assert prep._gpu_thread is None
    finally:
        prep.close()


def test_malformed_idle_diagnostics_flag_does_not_run_project_commands():
    prep = object.__new__(ProjectPreprocessor)
    prep.cfg = {"idle_diagnostics_enabled": "false"}
    updates = []
    prep._set_project = lambda root, **kwargs: updates.append((root, kwargs))
    prep.services = SimpleNamespace(repo_profile=lambda _: pytest.fail("must not inspect project commands"))

    assert prep._step_diagnostics({"root": "synthetic-root"}) is True
    assert updates and updates[0][0] == "synthetic-root"
    assert updates[0][1]["status"] == "complete"


def test_string_false_watcher_flag_does_not_restart_watcher(monkeypatch):
    import local_ai_hub.preprocess as preprocess_module

    created = []

    class FakeThread:
        def __init__(self, *, target, name, daemon):
            created.append((target, name, daemon))

        def start(self):
            pass

    class AliveThread:
        def is_alive(self):
            return True

    prep = object.__new__(ProjectPreprocessor)
    prep.enabled = True
    prep.cfg = {"fs_watcher_enabled": "false"}
    prep._stop = SimpleNamespace(is_set=lambda: False)
    prep._cpu_thread = AliveThread()
    prep._gpu_thread = AliveThread()
    prep._fs_watcher_thread = None
    prep._ensure_extra_cpu_threads = lambda: None
    prep._stats_lock = threading.Lock()
    prep._stats = {"watcher_restarts": 0}
    monkeypatch.setattr(preprocess_module.threading, "Thread", FakeThread)

    assert prep.ensure_running() is True
    assert prep._fs_watcher_thread is None
    assert created == []
    assert prep._stats["watcher_restarts"] == 0


def test_card_failure_reasons_are_bounded_and_redacted():
    from local_ai_hub.preprocess_status import fetch_card_failure_reasons

    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("CREATE TABLE file_refs(root,card_key,content_hash,size)")
        con.execute("CREATE TABLE content_cards(card_key,model)")
        con.execute("CREATE TABLE file_card_enrichment(content_hash,model,pipeline_version,status,last_error)")
        for index, (status, error) in enumerate([
            ("terminal_failure", "model card output was truncated"),
            ("terminal_failure", "private path and secret"),
            ("outcome_unknown", "private provider response"),
        ]):
            key = str(index)
            con.execute("INSERT INTO file_refs VALUES ('root',?,?,10)", (key, key))
            con.execute("INSERT INTO content_cards VALUES (?,'deterministic')", (key,))
            con.execute("INSERT INTO file_card_enrichment VALUES (?,'model','v',?,?)", (key, status, error))
        assert fetch_card_failure_reasons(con, ["root"], "model", "v", 100) == {
            "root": {"output_truncated": 1, "unclassified_failure": 1, "outcome_unknown": 1}
        }


def test_project_status_includes_card_failure_reason_without_private_text(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    prep = ProjectPreprocessor(config, SimpleNamespace(), SimpleNamespace(workspace_id=lambda _: "fixture"),
                               SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                               None, RepositoryTools(config))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        monkeypatch.setattr(prep, "_file_card_enrichment_enabled", lambda: True)
        monkeypatch.setattr(prep, "_configured_preprocessing_model", lambda: "model")
        monkeypatch.setattr(prep, "_file_card_pipeline_version", lambda: "v")
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) "
                        "VALUES ('card','hash','deterministic-stub','fixture','{}',0,0,0)")
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) "
                        "VALUES (?,'file.py','hash',10,1,'card',0)", (str(root.resolve()),))
            con.execute("INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,last_error,updated_at) "
                        "VALUES ('hash','model','v','terminal_failure',1,0,0,?,0)", ("private error text",))
        prep._invalidate_status_cache()
        project = prep.status(str(root))["projects"][0]
        assert project["file_card_failure_reasons"] == {"unclassified_failure": 1}
        assert project["recovery_action"] == "preprocess_resume"
        assert "private error text" not in str(project)
    finally:
        prep.close()


def test_directory_invalidation_ignores_outside_and_generated_paths(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    prep = object.__new__(ProjectPreprocessor)
    prep.repo_tools = SimpleNamespace(ignore_dirs={".git", "node_modules"})
    prep._dirty_lock = threading.Lock()
    prep._watch_revisions = {}
    prep._background_work_allowed = lambda: True
    requests = []
    prep.request_project_inventory = lambda path, *, content_recheck=False: requests.append((path, content_recheck)) or True
    assert not prep.notify_directory_changed(str(root), [str(tmp_path / "outside"), str(root / ".git")])
    assert not prep.notify_directory_changed(str(root), [str(root / "node_modules" / "pkg")])
    assert prep.notify_directory_changed(str(root), [str(root / "src"), str(root / "renamed")])
    assert requests == [(str(root.resolve()), True)]


def test_full_inventory_hides_watcher_fingerprint_until_complete(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    prep = ProjectPreprocessor(config, SimpleNamespace(), SimpleNamespace(workspace_id=lambda _: "fixture"),
                               SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                               None, RepositoryTools(config))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        monkeypatch.setattr(prep, "_watcher_covers", lambda _: True)
        key = str(root.resolve())
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET status='complete',phase='complete',inventory_hash='fixture',"
                        "inventory_request_generation=1,inventory_completed_generation=1 WHERE root=?", (key,))
        before = prep.cache_fingerprint(key)
        assert before is not None
        assert prep.request_project_inventory(key)
        assert prep.cache_fingerprint(key) is None
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET status='running',phase='hash',"
                        "inventory_completed_generation=inventory_request_generation WHERE root=?", (key,))
        assert prep.cache_fingerprint(key) is None
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET status='complete',phase='complete' WHERE root=?", (key,))
        after = prep.cache_fingerprint(key)
        assert after is not None and after["fingerprint"] != before["fingerprint"]
    finally:
        prep.close()


def test_watch_events_during_admission_pause_are_reconciled(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    prep = ProjectPreprocessor(config, SimpleNamespace(), SimpleNamespace(workspace_id=lambda _: "fixture"),
                               SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                               None, RepositoryTools(config))
    original_stop = prep._stop
    allowed = True
    stopped = False
    requests = []

    class Observer:
        def start(self): pass
        def schedule(self, handler, path, recursive):
            nonlocal allowed
            allowed = False
            handler.on_any_event(SimpleNamespace(event_type="modified", is_directory=False,
                                               src_path=str(root / "file.py")))
            assert prep._missed_watch_events[str(root.resolve())] == 1
            allowed = True
            return object()
        def unschedule(self, watch): pass
        def stop(self): pass
        def join(self, timeout): pass

    def wait_once(timeout):
        nonlocal stopped
        stopped = True

    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        # This fixture intentionally supplies its own observer/events, unlike
        # the separate native watcher worker integration below.
        watchdog = ModuleType("watchdog")
        watchdog.__path__ = []
        events = ModuleType("watchdog.events")
        events.FileSystemEventHandler = type("FileSystemEventHandler", (), {})
        observers = ModuleType("watchdog.observers")
        observers.Observer = Observer
        monkeypatch.setitem(sys.modules, "watchdog", watchdog)
        monkeypatch.setitem(sys.modules, "watchdog.events", events)
        monkeypatch.setitem(sys.modules, "watchdog.observers", observers)
        monkeypatch.setattr("local_ai_hub.preprocess_scheduler._use_iocp_preprocess_watcher", lambda: False)
        monkeypatch.setattr(prep, "_background_work_allowed", lambda: allowed)
        monkeypatch.setattr(prep, "request_project_inventory", lambda path, *, content_recheck=False: requests.append((path, content_recheck)) or True)
        prep._stop = SimpleNamespace(is_set=lambda: stopped, wait=wait_once)
        prep._fs_watcher_loop()
        # Attachment and the known missed event are one durable recheck.
        assert requests == [(str(root.resolve()), True)]
        assert not prep._missed_watch_events
    finally:
        prep._stop = original_stop
        prep.close()


@pytest.mark.parametrize("with_rag", [False, True])
def test_cpu_worker_resumes_persisted_project(tmp_path, monkeypatch, with_rag):
    root = tmp_path / "project"
    root.mkdir()
    (root / "orders.py").write_text("def can_ship(paid):\n    return paid\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "nested.py").write_text("def nested_rule():\n    return True\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "reject_temp_projects": False, "cpu_workers": 1,
                          "startup_delay_seconds": 0, "poll_seconds": 0.2, "fs_watcher_enabled": True,
                          "watcher_refresh_seconds": 1,
                          "disable_llm_card_synthesis": True, "idle_diagnostics_enabled": False},
        "features": {"rag": with_rag, "call_graph": True},
        "code_intelligence": {"preprocess_serena": False},
    }
    # This fixture exercises the real CPU scheduler without any GPU worker.
    monkeypatch.setattr(ProjectPreprocessor, "_gpu_loop", lambda self: None)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    services = SimpleNamespace(repo_profile=lambda _: {"validation_commands": []}, repo_map=lambda *a: {},
                               _hybrid_context=lambda *a, **k: {"evidence": []})

    class FixtureEmbeddings:
        def embed(self, texts, **_kwargs):
            return {"success": True, "embedding_space_id": "fixture-space", "model": "fixture",
                    "backend": "fixture", "device": "cpu", "model_digest": "verified-fixture-v1",
                    "embeddings": [[1.0, 0.0] for _ in texts]}

    def open_preprocessor():
        repo = RepositoryTools(config)
        if with_rag:
            rag = RAGStore(config, FixtureEmbeddings())
            route = {"language": "en", "model": "fixture", "backend": "fixture", "device": "cpu",
                     "model_digest": "verified-fixture-v1"}
            monkeypatch.setattr(rag, "_embedding_retrieval_route", lambda *a, **k: route)
            monkeypatch.setattr(rag, "_embedding_space_id", lambda *a, **k: "fixture-space")
        else:
            rag = SimpleNamespace(workspace_id=lambda _: "fixture")
        return ProjectPreprocessor(config, services, rag,
                                   scheduler, None, repo, code_index=CodeIndex(config, repo),
                                   deterministic=DeterministicEngine(config, repo))

    def close(prep):
        prep.close()
        prep.deterministic.close()
        prep.code_index.close()

    prep = open_preprocessor()
    try:
        assert prep._cpu_thread.is_alive()
        assert prep.register(str(root))["success"]
        prep.pause(str(root))
        assert prep._project_row(str(root))["paused"] == 1
    finally:
        close(prep)

    prep = open_preprocessor()
    try:
        assert prep._project_row(str(root))["paused"] == 1
        prep.resume(str(root))
        def wait_complete():
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                row = prep._project_row(str(root))
                if row["status"] == "complete":
                    return
                assert prep._cpu_thread.is_alive(), dict(row)
                time.sleep(0.05)
            frame = sys._current_frames().get(prep._cpu_thread.ident)
            stack = "".join(traceback.format_stack(frame)) if frame else "worker stopped"
            pytest.fail(f"CPU worker did not complete: {dict(row)}\n{stack}")

        wait_complete()
        assert prep.code_index.find_declaration(str(root), "nested_rule", path="src/nested.py")["success"]
        if with_rag:
            workspace = prep.rag.workspace_id(str(root))
            found = prep.rag.search("can_ship", workspace=workspace, lexical_only=True)
            assert any(row["path"] == "orders.py" for row in found["results"])
        def wait_nested(path, present):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                found = prep.code_index.find_declaration(str(root), "nested_rule", path=path)["success"]
                if found == present:
                    return
                assert prep._cpu_thread.is_alive() and prep._fs_watcher_thread.is_alive()
                time.sleep(0.1)
            pytest.fail(f"Watcher did not reconcile {path}: {dict(prep._project_row(str(root)))}")
        original_inventory = prep.repo_tools.file_inventory
        inventory_snapshot_ready = threading.Event()
        finish_stale_inventory = threading.Event()
        paused_inventory_once = False

        def capture_stale_inventory(path, *args, **kwargs):
            nonlocal paused_inventory_once
            snapshot = original_inventory(path, *args, **kwargs)
            if not paused_inventory_once and str(path) == str(root):
                paused_inventory_once = True
                inventory_snapshot_ready.set()
                if not finish_stale_inventory.wait(10):
                    raise TimeoutError("directory inventory race fixture did not resume")
            return snapshot

        request_generation = int(prep._project_row(str(root))["inventory_request_generation"])
        monkeypatch.setattr(prep.repo_tools, "file_inventory", capture_stale_inventory)
        assert prep.request_project_inventory(str(root))
        assert inventory_snapshot_ready.wait(10), "inventory worker did not reach controlled snapshot"

        def wait_directory_event(expected_generation):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                row = prep._project_row(str(root))
                if int(row["inventory_request_generation"]) >= expected_generation:
                    return
                assert prep._cpu_thread.is_alive() and prep._fs_watcher_thread.is_alive(), dict(row)
                time.sleep(0.05)
            pytest.fail(f"directory event did not request inventory: {dict(prep._project_row(str(root)))}")

        try:
            (root / "src").rename(root / "raced-move")
            wait_directory_event(request_generation + 2)
            (root / "raced-move").rename(root / "raced-final")
            wait_directory_event(request_generation + 3)
        finally:
            finish_stale_inventory.set()
            monkeypatch.setattr(prep.repo_tools, "file_inventory", original_inventory)
        wait_nested("raced-final/nested.py", True)
        wait_nested("src/nested.py", False)
        wait_nested("raced-move/nested.py", False)
        wait_complete()
        (root / "raced-final").rename(root / "moved")
        wait_nested("moved/nested.py", True)
        wait_nested("src/nested.py", False)
        (root / "moved").rename(tmp_path / "outside")
        wait_nested("moved/nested.py", False)
        wait_complete()
        assert prep.code_index.find_declaration(str(root), "can_ship", path="orders.py")["success"]
        deadline = time.monotonic() + 15
        while str(root) not in prep._watched_roots and time.monotonic() < deadline:
            assert prep._fs_watcher_thread.is_alive()
            time.sleep(0.05)
        assert str(root) in prep._watched_roots
        (root / "orders.py").write_text("def can_ship_settled(paid):\n    return paid is True\n", encoding="utf-8")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if prep.code_index.find_declaration(str(root), "can_ship_settled", path="orders.py")["success"]:
                break
            assert prep._cpu_thread.is_alive() and prep._fs_watcher_thread.is_alive()
            time.sleep(0.1)
        else:
            pytest.fail(f"Watcher did not reindex the edit: {dict(prep._project_row(str(root)))}")
        wait_complete()
        (root / "orders.py").unlink()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if not prep.code_index.find_declaration(str(root), "can_ship_settled", path="orders.py")["success"]:
                break
            assert prep._cpu_thread.is_alive() and prep._fs_watcher_thread.is_alive()
            time.sleep(0.1)
        else:
            pytest.fail(f"Watcher did not prune the deleted file: {dict(prep._project_row(str(root)))}")
        # Code-index pruning commits before the separate file-reference store.
        # A previous complete status can still be visible during that interval.
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            with closing(prep._connect()) as con:
                reference = con.execute(
                    "SELECT 1 FROM file_refs WHERE root=? AND path='orders.py'", (str(root),)
                ).fetchone()
            if reference is None:
                break
            assert prep._cpu_thread.is_alive() and prep._fs_watcher_thread.is_alive()
            time.sleep(0.1)
        else:
            pytest.fail(f"Watcher did not remove the file reference: {dict(prep._project_row(str(root)))}")
        wait_complete()
        with closing(prep._connect()) as con:
            assert con.execute("SELECT 1 FROM file_refs WHERE root=? AND path='orders.py'", (str(root),)).fetchone() is None
        if with_rag:
            found = prep.rag.search("can_ship_settled", workspace=workspace, lexical_only=True)
            assert not any(row["path"] == "orders.py" for row in found["results"])
    finally:
        close(prep)

    # A change made while no watcher is attached must be found on reopen.
    (root / "orders.py").write_text("def can_ship_offline():\n    return True\n", encoding="utf-8")
    prep = open_preprocessor()
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if prep.code_index.find_declaration(str(root), "can_ship_offline", path="orders.py")["success"]:
                break
            assert prep._cpu_thread.is_alive() and prep._fs_watcher_thread.is_alive()
            time.sleep(0.1)
        else:
            pytest.fail(f"Reattached watcher missed offline edit: {dict(prep._project_row(str(root)))}")
        wait_complete()
    finally:
        close(prep)


@pytest.mark.parametrize("with_rag", [False, True])
def test_registered_project_runs_to_completion_after_pause_and_reopen(tmp_path, monkeypatch, with_rag):
    root = tmp_path / "project"
    root.mkdir()
    (root / "orders.py").write_text("def can_ship(paid):\n    return paid\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "reject_temp_projects": False,
                          "disable_llm_card_synthesis": True, "idle_diagnostics_enabled": False},
        "features": {"rag": with_rag, "call_graph": True},
        "code_intelligence": {"preprocess_serena": False},
    }
    services = SimpleNamespace(repo_profile=lambda _: {"validation_commands": []}, repo_map=lambda *a: {},
                               _hybrid_context=lambda *a, **k: {"evidence": []})
    route = {"language": "en", "model": "fixture", "backend": "fixture", "device": "cpu",
             "model_digest": "verified-fixture-v1"}

    class SyntheticEmbeddings:
        calls = 0

        def embed(self, texts, **kwargs):
            self.calls += 1
            return {"success": True, "embedding_space_id": "fixture-space",
                    **{key: route[key] for key in ("model", "backend", "device", "model_digest")},
                    "embeddings": [[1.0, 0.0] for _ in texts]}

    embeddings = SyntheticEmbeddings()
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    # Drive durable steps explicitly; background workers would race this fixture.
    monkeypatch.setattr(ProjectPreprocessor, "_cpu_loop", lambda self: None)
    monkeypatch.setattr(ProjectPreprocessor, "_gpu_loop", lambda self: None)
    monkeypatch.setattr(ProjectPreprocessor, "_ensure_extra_cpu_threads", lambda self: None)
    monkeypatch.setattr(ProjectPreprocessor, "_fs_watcher_loop", lambda self: None)

    def open_preprocessor():
        repo_tools = RepositoryTools(config)
        deterministic = DeterministicEngine(config, repo_tools)
        code_index = CodeIndex(config, repo_tools)
        if with_rag:
            rag = RAGStore(config, embeddings)
            monkeypatch.setattr(rag, "_embedding_retrieval_route", lambda *a, **k: route)
            monkeypatch.setattr(rag, "_embedding_space_id", lambda *a, **k: "fixture-space")
        else:
            rag = SimpleNamespace(workspace_id=lambda _: "fixture-workspace")
        prep = ProjectPreprocessor(config, services, rag, scheduler, None, repo_tools,
                                   code_index=code_index, deterministic=deterministic)
        prep._yield = lambda: False
        prep._background_work_allowed = lambda: True
        prep._scheduler_background_allowed = lambda: True
        return prep

    prep = open_preprocessor()
    try:
        assert prep.register(str(root))["success"]
        assert prep._step(dict(prep._project_row(str(root))))
        prep.pause(str(root))
    finally:
        prep.close()
        prep.deterministic.close()
        prep.code_index.close()


    prep = open_preprocessor()
    try:
        paused = prep._project_row(str(root))
        assert paused["paused"] == 1
        assert prep._step(dict(paused)) is False
        prep.resume(str(root))
        # A failed checkpoint must not become runnable before its retry time.
        prep._record_project_step_failure(str(root), TimeoutError("private fixture endpoint"), 0.1)
        failed = prep._project_row(str(root))
        assert failed["status"] == "error" and failed["paused"] == 0
        public = prep.status(str(root))["projects"][0]
        assert public["error_code"] == "operation_timeout"
        assert "private fixture endpoint" not in str(public)
        assert failed["retry_after"] > time.time()
        assert prep._next_cpu_project(rebalance=False) is None
        prep._set_project(str(root), retry_after=0)
        assert prep._next_cpu_project(rebalance=False)["root"] == str(root)

        class TerminalFixtureError(RuntimeError):
            retryable = False
            error_code = "source_access_denied"

        prep._record_project_step_failure(str(root), TerminalFixtureError("terminal fixture failure"), 0.1)
        failed = prep._project_row(str(root))
        assert failed["status"] == "error" and failed["paused"] == 1
        assert prep._next_cpu_project(rebalance=False) is None
        assert prep.resume(str(root))["success"]
        prep._record_project_step_failure(str(root), WriteOutcomeUnknown("private write"), 0.1)
        public = prep.status(str(root))["projects"][0]
        assert public["paused"] and public["error_code"] == "write_outcome_unknown"
        assert public["recovery_action"] == "inspect_unknown_outcome"
        assert prep._next_cpu_project(rebalance=False) is None
        assert prep.resume(str(root))["success"]
        # If even the pause cannot be persisted, admission stays closed until
        # an explicit resume successfully records a fresh inventory request.
        with monkeypatch.context() as patch:
            def unavailable_write(*args, **kwargs):
                raise OSError("fixture storage unavailable")
            patch.setattr(prep, "_set_project", unavailable_write)
            patch.setattr(prep, "_wait_after_state_write_failure", lambda *args: None)
            prep._record_project_step_failure(str(root), WriteOutcomeUnknown("private write"), 0.1)
        current = dict(prep._project_row(str(root)))
        public = prep.status(str(root))["projects"][0]
        assert public["paused"] and public["error_code"] == "write_outcome_unknown"
        assert public["recovery_action"] == "inspect_unknown_outcome"
        assert prep._next_cpu_project(rebalance=False) is None
        assert prep._run_project_step(current) is None
        assert prep.resume(str(root))["success"]
        assert str(root) not in prep._unconfirmed_writes
        def finish():
            phases = []
            for _ in range(100):
                row = dict(prep._project_row(str(root)))
                if row["status"] == "complete":
                    return row, phases
                phases.append(row["phase"])
                assert prep._step(row), (row["phase"], row["status"], phases)
            raise AssertionError(f"preprocessing did not finish: {phases}")

        row, phases = finish()
        assert row["phase"] == "complete" and row["last_complete_at"]
        assert {"hash", "code_index", "deterministic", "files", "project"}.issubset(phases)
        assert prep.code_index.find_declaration(str(root), "can_ship", path="orders.py")["success"]
        if with_rag:
            assert "rag" in phases and embeddings.calls > 0
            workspace = prep.rag.workspace_id(str(root))
            found = prep.rag.search("can_ship", workspace=workspace, lexical_only=True)
            assert any(row["path"] == "orders.py" for row in found["results"])
        with closing(prep._connect()) as con:
            assert con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path='orders.py'", (str(root),)).fetchone()[0]
            assert con.execute("SELECT 1 FROM project_cards WHERE root=?", (str(root),)).fetchone()
        with closing(prep.deterministic._connect()) as con:
            assert con.execute("SELECT 1 FROM files WHERE root=? AND path='orders.py'", (str(root),)).fetchone()

        updated = b"def can_ship_settled(paid):\n    return paid is True\n"
        (root / "orders.py").write_bytes(updated)
        assert prep.request_project_inventory(str(root))
        row, phases = finish()
        assert "inventory" in phases and "hash" in phases and "deterministic" in phases
        assert prep.code_index.find_declaration(str(root), "can_ship_settled", path="orders.py")["success"]
        assert not prep.code_index.find_declaration(str(root), "can_ship", path="orders.py")["success"]
        with closing(prep._connect()) as con:
            digest = con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path='orders.py'", (str(root),)).fetchone()[0]
            assert digest == hashlib.sha256(updated).hexdigest()
            if with_rag:
                assert con.execute("SELECT rag_hash FROM file_refs WHERE root=? AND path='orders.py'", (str(root),)).fetchone()[0] == digest
        with closing(prep.deterministic._connect()) as con:
            assert con.execute("SELECT content_hash FROM files WHERE root=? AND path='orders.py'", (str(root),)).fetchone()[0] == digest

        (root / "orders.py").unlink()
        assert prep.request_project_inventory(str(root))
        row, phases = finish()
        assert not prep.code_index.find_declaration(str(root), "can_ship_settled", path="orders.py")["success"]
        with closing(prep._connect()) as con:
            assert con.execute("SELECT 1 FROM file_refs WHERE root=? AND path='orders.py'", (str(root),)).fetchone() is None
        with closing(prep.deterministic._connect()) as con:
            assert con.execute("SELECT 1 FROM files WHERE root=? AND path='orders.py'", (str(root),)).fetchone() is None
        if with_rag:
            found = prep.rag.search("can_ship_settled", workspace=workspace, lexical_only=True)
            assert not any(row["path"] == "orders.py" for row in found["results"])

        # Simulate a file disappearing after inventory and before its batch read.
        original_batch = prep.deterministic.update_files_batch
        original_file = prep.deterministic.update_file

        def check_disappearance(name, *, single=False, replace_with_dir=False):
            transient = root / name
            transient.write_text("def transient_rule():\n    return True\n", encoding="utf-8")
            removed = False

            def remove_source():
                nonlocal removed
                assert not removed, "obsolete source was retried before inventory"
                transient.unlink()
                if replace_with_dir:
                    transient.mkdir()
                    (transient / "child.py").write_text("child = True\n", encoding="utf-8")
                removed = True

            def batch_update(batch_root, batch):
                if any(path == name for path, _ in batch):
                    remove_source()
                return original_batch(batch_root, batch)

            def file_update(batch_root, path, digest):
                if path == name:
                    remove_source()
                return original_file(batch_root, path, digest)

            with monkeypatch.context() as patch:
                patch.setattr(prep.deterministic, "update_files_batch", None if single else batch_update)
                patch.setattr(prep.deterministic, "update_file", file_update)
                assert prep.request_project_inventory(str(root))
                _, phases = finish()
            assert removed and phases.count("inventory") >= 2
            assert phases[phases.index("inventory", 1) - 1] == "deterministic"
            with closing(prep._connect()) as con:
                refs = {r[0] for r in con.execute("SELECT path FROM file_refs WHERE root=?", (str(root),))}
            assert name not in refs
            if replace_with_dir:
                assert f"{name}/child.py" in refs

        check_disappearance("transient.py")
        check_disappearance("replaced.py", replace_with_dir=True)
        check_disappearance("single.py", single=True)

        vanished = root / "vanished.py"
        vanished.write_text("def gone(): return 42\n", encoding="utf-8")
        index_batch = prep.code_index.update_files_batch

        def remove_during_code_index(batch_root, batch, **kwargs):
            if any(path == vanished.name for path, _ in batch):
                vanished.unlink()
            return index_batch(batch_root, batch, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(prep.code_index, "update_files_batch", remove_during_code_index)
            assert prep.request_project_inventory(str(root))
            _, phases = finish()
        assert not vanished.exists()
        assert phases[phases.index("inventory", 1) - 1] == "code_index"
    finally:
        prep.close()
        prep.deterministic.close()
        prep.code_index.close()

def test_overlapping_directory_moves_during_inventory_reconcile_latest_tree(tmp_path, monkeypatch):
    root = tmp_path / "project"
    original = root / "src"
    original.mkdir(parents=True)
    (original / "nested.py").write_text("def latest_rule():\n    return True\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "reject_temp_projects": False,
                          "disable_llm_card_synthesis": True, "idle_diagnostics_enabled": False},
        "features": {"rag": False, "call_graph": True},
        "code_intelligence": {"preprocess_serena": False},
    }
    services = SimpleNamespace(repo_profile=lambda _: {"validation_commands": []}, repo_map=lambda *a: {},
                               _hybrid_context=lambda *a, **k: {"evidence": []})
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    monkeypatch.setattr(ProjectPreprocessor, "_cpu_loop", lambda self: None)
    monkeypatch.setattr(ProjectPreprocessor, "_gpu_loop", lambda self: None)
    monkeypatch.setattr(ProjectPreprocessor, "_ensure_extra_cpu_threads", lambda self: None)
    monkeypatch.setattr(ProjectPreprocessor, "_fs_watcher_loop", lambda self: None)
    repo_tools = RepositoryTools(config)
    deterministic = DeterministicEngine(config, repo_tools)
    code_index = CodeIndex(config, repo_tools)
    prep = ProjectPreprocessor(
        config, services, SimpleNamespace(workspace_id=lambda _: "fixture-workspace"),
        scheduler, None, repo_tools, code_index=code_index, deterministic=deterministic,
    )
    prep._yield = lambda: False
    prep._background_work_allowed = lambda: True
    prep._scheduler_background_allowed = lambda: True
    inventory_captured = threading.Event()
    allow_inventory_to_finish = threading.Event()
    original_inventory = repo_tools.file_inventory
    step_result = []
    step_error = []
    try:
        assert prep.register(str(root))["success"]
        initial = dict(prep._project_row(str(root)))
        initial_generation = int(initial["inventory_request_generation"])

        def delayed_inventory(*args, **kwargs):
            snapshot = original_inventory(*args, **kwargs)
            inventory_captured.set()
            if not allow_inventory_to_finish.wait(10):
                raise TimeoutError("synthetic inventory barrier was not released")
            return snapshot

        monkeypatch.setattr(repo_tools, "file_inventory", delayed_inventory)

        def run_initial_step():
            try:
                step_result.append(prep._step(initial))
            except BaseException as exc:
                step_error.append(exc)

        worker = threading.Thread(target=run_initial_step)
        worker.start()
        assert inventory_captured.wait(10)

        moved = root / "moved"
        latest = root / "latest"
        original.rename(moved)
        moved.rename(latest)
        barrier = threading.Barrier(3)
        event_results = []

        def publish_move(paths):
            barrier.wait(timeout=5)
            event_results.append(prep.notify_directory_changed(str(root), paths))

        events = [
            threading.Thread(target=publish_move, args=([str(original), str(moved)],)),
            threading.Thread(target=publish_move, args=([str(moved), str(latest)],)),
        ]
        for event in events:
            event.start()
        barrier.wait(timeout=5)
        for event in events:
            event.join(timeout=10)
            assert not event.is_alive()
        assert event_results == [True, True]

        allow_inventory_to_finish.set()
        worker.join(timeout=10)
        assert not worker.is_alive()
        assert not step_error, step_error
        assert step_result == [True]

        for _ in range(50):
            row = dict(prep._project_row(str(root)))
            if (row["status"] == "complete"
                    and row["inventory_completed_generation"] >= row["inventory_request_generation"]):
                break
            assert prep._step(row), (row["phase"], row["status"])
        else:
            pytest.fail(f"overlapping moves did not reconcile: {dict(prep._project_row(str(root)))}")

        assert prep.code_index.find_declaration(str(root), "latest_rule", path="latest/nested.py")["success"]
        assert not prep.code_index.find_declaration(str(root), "latest_rule", path="src/nested.py")["success"]
        assert not prep.code_index.find_declaration(str(root), "latest_rule", path="moved/nested.py")["success"]
        with closing(prep._connect()) as con:
            rows = con.execute("SELECT path FROM file_refs WHERE root=? ORDER BY path", (str(root.resolve()),)).fetchall()
        paths = {str(row["path"]) for row in rows}
        assert "latest/nested.py" in paths
        assert not {"src/nested.py", "moved/nested.py"}.intersection(paths)
        assert int(prep._project_row(str(root))["inventory_request_generation"]) == initial_generation + 2
    finally:
        allow_inventory_to_finish.set()
        prep.close()
        deterministic.close()
        code_index.close()
