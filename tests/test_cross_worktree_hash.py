import time
import threading
import hashlib
import json
from contextlib import closing
from pathlib import Path
import subprocess

from local_ai_hub.config import load_config
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.rag import RAGStore, _fragment_hash
import local_ai_hub.preprocess as preprocess_module
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def _config(tmp_path: Path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f'''[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nstate_dir="{(tmp_path / "state").as_posix()}"\n[hardware]\nprofile="cpu"\n[preprocessing]\nenabled=false\nfs_watcher_enabled=false\nhash_files_per_step=2\n''',
        encoding="utf-8",
    )
    return load_config(str(cfg))


class _Noop:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class _Rag:
    index_reset = False


def _insert_project(pre: ProjectPreprocessor, root: Path):
    now = time.time()
    with closing(pre._connect()) as con:
        con.execute(
            "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(root), "w", "running", "hash", 0, 0, now, now, 0, 0, now, "test"),
        )
        for i in range(4):
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (str(root), f"f{i}.py", "old", 1, 1, 1, None, 0, None, now),
            )
        con.commit()


def test_hash_phase_hashes_each_file_once_across_batches(tmp_path: Path):
    config = _config(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    for i in range(4):
        (root / f"f{i}.py").write_text(f"value = {i}\n", encoding="utf-8")
    tools = RepositoryTools(config)
    pre = ProjectPreprocessor(config, _Noop(), _Rag(), _Noop(), _Noop(), tools)
    hashed = []
    hash_file = tools._hash_file_only
    def observe(path):
        hashed.append(path.name)
        return hash_file(path)
    tools._hash_file_only = observe
    try:
        _insert_project(pre, root)
        assert pre._step_hash(dict(pre._project_row(str(root))))
        assert pre._step_hash(dict(pre._project_row(str(root))))
        assert sorted(hashed) == [f"f{i}.py" for i in range(4)]
        with closing(pre._connect()) as con:
            rows = con.execute("SELECT path,content_hash,needs_hash FROM file_refs WHERE root=? ORDER BY path", (str(root),)).fetchall()
        assert [(row[0], row[1], row[2]) for row in rows] == [
            (f"f{i}.py", hashlib.sha256((root / f"f{i}.py").read_bytes()).hexdigest(), 0) for i in range(4)
        ]
    finally:
        pre.close()


def test_new_clean_worktree_hashes_actual_bytes(tmp_path: Path):
    config = _config(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "app.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "app.py"], cwd=root, check=True, capture_output=True)
    tools = RepositoryTools(config)
    pre = ProjectPreprocessor(config, _Noop(), _Rag(), _Noop(), _Noop(), tools)
    try:
        _insert_project_for_inventory(pre, root)
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        assert pre._step_hash(dict(pre._project_row(str(root))))
        with closing(pre._connect()) as con:
            row = con.execute(
                "SELECT content_hash,needs_hash FROM file_refs WHERE root=? AND path='app.py'",
                (str(root),),
            ).fetchone()
        assert row[0] == hashlib.sha256((root / "app.py").read_bytes()).hexdigest()
        assert row[1] == 0
    finally:
        pre.close()


def test_new_worktree_links_existing_content_card_across_app_release(tmp_path: Path, monkeypatch):
    config = _config(tmp_path)
    model = "configured-model"
    config["preprocessing"]["model"] = model
    root = tmp_path / "repo"
    root.mkdir()
    (root / "app.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "app.py"], cwd=root, check=True, capture_output=True)
    tools = RepositoryTools(config)
    pre = ProjectPreprocessor(config, _Noop(), _Rag(), _Noop(), _Noop(), tools)
    try:
        _insert_project_for_inventory(pre, root)
        now = time.time()
        content_hash = hashlib.sha256((root / "app.py").read_bytes()).hexdigest()
        card_key = pre._content_card_key(content_hash)
        card_json = json.dumps({
            "purpose": "Stored source facts", "symbols": [], "dependencies": [],
            "side_effects": [], "risks": [], "tests": [], "keywords": [],
        })
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?)",
                (
                    card_key, content_hash, model,
                    preprocess_module.PREPROCESS_ANALYZER_VERSION, card_json, now, now, 0,
                ),
            )
            con.commit()
        # A normal Hub release must not make semantically unchanged cards miss.
        monkeypatch.setattr(preprocess_module, "__version__", "next-release", raising=False)
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        assert pre._step_hash(dict(pre._project_row(str(root))))
        with closing(pre._connect()) as con:
            card = con.execute(
                "SELECT card_key FROM file_refs WHERE root=? AND path='app.py'",
                (str(root),),
            ).fetchone()[0]
        assert card == card_key
    finally:
        pre.close()


def test_file_card_cache_hits_share_one_writer_transaction(tmp_path: Path, monkeypatch):
    config = _config(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    tools = RepositoryTools(config)
    pre = ProjectPreprocessor(config, _Noop(), _Rag(), _Noop(), _Noop(), tools)
    pre._file_card_enrichment_enabled = lambda: False
    try:
        now = time.time()
        with closing(pre._connect()) as con:
            for name, digest in (("a.py", "hash-a"), ("b.py", "hash-b")):
                con.execute(
                    "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (str(root), name, digest, 1, 1, 0, digest, 0, None, now),
                )
                con.execute(
                    "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,0)",
                    (pre._path_file_card_key(digest, "deterministic", str(root), name), digest,
                     "deterministic", preprocess_module.PREPROCESS_ANALYZER_VERSION, "{}", now, now),
                )
            items = con.execute("SELECT * FROM file_refs WHERE root=? ORDER BY path", (str(root),)).fetchall()
            con.commit()

        pre._find_next_files = lambda *_args, **_kwargs: items
        original_connect = pre._connect
        original_write = pre._write_retry
        connection_count = 0
        transaction_count = 0

        def counted_connect():
            nonlocal connection_count
            connection_count += 1
            return original_connect()

        def counted_write(operation, **kwargs):
            def record(con):
                nonlocal transaction_count
                transaction_count += 1
                return operation(con)
            return original_write(record, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(pre, "_connect", counted_connect)
            patch.setattr(pre, "_write_retry", counted_write)
            assert pre._step_file_card({"root": str(root), "force_refresh": 0}) is True

        # One read checks for pending hashes before the shared cache write.
        assert connection_count == 1
        assert transaction_count == 1
        with closing(pre._connect()) as con:
            cards = con.execute(
                "SELECT path,card_key FROM file_refs WHERE root=? ORDER BY path",
                (str(root),),
            ).fetchall()
        assert [(row["path"], row["card_key"]) for row in cards] == [
            (name, pre._path_file_card_key(f"hash-{name[0]}", "deterministic", str(root), name))
            for name in ("a.py", "b.py")
        ]
    finally:
        pre.close()


def test_watcher_event_invalidates_only_its_git_hash_entry(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()

    class _Rows:
        def fetchall(self):
            return [(str(root),)]

    class _Connection:
        def execute(self, *_args):
            return _Rows()

        def close(self):
            return None

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._background_work_allowed = lambda: True
    pre._db_lock = threading.Lock()
    pre._dirty_lock = threading.Lock()
    pre._hash_git_maps_lock = threading.Lock()
    pre._hash_git_maps = {
        (str(root), 0): {
            "src/changed.py": "git:old-changed",
            "src/untouched.py": "git:still-valid",
        }
    }
    pre._dirty_paths = {}
    code_prune_key = (str(root), 0, "settings", 1)
    deterministic_prune_key = (str(root), 0)
    pre._code_index_pruned_generations = {code_prune_key}
    pre._deterministic_pruned_generations = {deterministic_prune_key}
    pre._watch_revisions = {}
    pre._watch_relevant = lambda *_args: "src/changed.py"
    pre._connect = _Connection
    pre._write_retry = lambda operation: operation(_Connection())
    pre._rebalance_processing_slots = lambda *_args, **_kwargs: None
    pre._cpu_wakeup = threading.Event()

    assert pre.notify_path_changed(str(root / "src" / "changed.py")) is True

    assert pre._hash_git_maps[(str(root), 0)] == {
        "src/untouched.py": "git:still-valid"
    }
    assert pre._code_index_pruned_generations == {code_prune_key}
    assert pre._deterministic_pruned_generations == {deterministic_prune_key}


def _insert_project_for_inventory(pre: ProjectPreprocessor, root: Path):
    now = time.time()
    with closing(pre._connect()) as con:
        con.execute(
            "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(root), "w", "running", "inventory", 0, 0, now, now, 0, 0, now, "test"),
        )
        con.commit()


def test_inventory_request_reuses_unchanged_hashes_and_preserves_pending_work(tmp_path: Path):
    config = _config(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    for name in ("a.py", "b.py", "c.py"):
        (root / name).write_text("value = 1\n", encoding="utf-8")
    pre = ProjectPreprocessor(config, _Noop(), _Rag(), _Noop(), _Noop(), RepositoryTools(config))
    try:
        _insert_project_for_inventory(pre, root)
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        while True:
            with closing(pre._connect()) as con:
                pending = con.execute("SELECT count(*) FROM file_refs WHERE root=? AND needs_hash=1", (str(root),)).fetchone()[0]
            if not pending:
                break
            assert pre._step_hash(dict(pre._project_row(str(root))))
        with closing(pre._connect()) as con:
            con.execute("UPDATE file_refs SET needs_hash=1 WHERE root=? AND path='b.py'", (str(root),))
            con.execute("UPDATE projects SET phase='inventory',inventory_request_generation=inventory_request_generation+1,force_refresh=0 WHERE root=?", (str(root),))
            con.commit()
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        with closing(pre._connect()) as con:
            assert [r[0] for r in con.execute("SELECT path FROM file_refs WHERE root=? AND needs_hash=1", (str(root),))] == ["b.py"]
            con.execute("UPDATE projects SET phase='inventory',force_refresh=1 WHERE root=?", (str(root),))
            con.commit()
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        with closing(pre._connect()) as con:
            assert con.execute("SELECT count(*) FROM file_refs WHERE root=? AND needs_hash=1", (str(root),)).fetchone()[0] == 3
    finally:
        pre.close()


def test_worktree_discovery_preserves_a_manual_pause(tmp_path: Path):
    config = _config(tmp_path)
    parent, sibling = tmp_path / "repo", tmp_path / "repo-wt"
    parent.mkdir()
    sibling.mkdir()
    pre = ProjectPreprocessor(config, _Noop(), _Rag(), _Noop(), _Noop(), RepositoryTools(config))
    try:
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(sibling), "w", "paused", "inventory", 0, 0, now, now, 0, 1, now, "agent"),
            )
            con.commit()
        pre._related_worktrees = lambda _root: [str(sibling)]

        pre._register_discovered_worktrees(str(parent))

        with closing(pre._connect()) as con:
            row = con.execute("SELECT status,paused FROM projects WHERE root=?", (str(sibling),)).fetchone()
        assert tuple(row) == ("paused", 1)
    finally:
        pre.close()


def test_major_inventory_change_preserves_derived_cache_rows(tmp_path: Path):
    config = _config(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "app.py"
    source.write_text("value = 1\n", encoding="utf-8")
    tools = RepositoryTools(config)
    pre = ProjectPreprocessor(config, _Noop(), _Rag(), _Noop(), _Noop(), tools)
    try:
        _insert_project_for_inventory(pre, root)
        stat_result = source.stat()
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute(
                "UPDATE projects SET structural_hash='previous-analyzer' WHERE root=?",
                (str(root),),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (str(root), "app.py", "same-content", stat_result.st_size, stat_result.st_mtime_ns, 0, "same-content", 0, "card", now),
            )
            con.execute(
                "INSERT INTO module_cards(root,module,revision_hash,card_json,updated_at) VALUES(?,?,?,?,?)",
                (str(root), "app", "same-revision", "{}", now),
            )
            con.execute(
                "INSERT INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                (str(root), "same-revision", "{}", now),
            )
            con.execute(
                "INSERT INTO hot_query_state(root,query,revision_hash,updated_at) VALUES(?,?,?,?)",
                (str(root), "query", "same-revision", now),
            )
            con.execute(
                "INSERT INTO task_capsules(root,query,revision_hash,capsule_json,updated_at) VALUES(?,?,?,?,?)",
                (str(root), "query", "same-revision", "{}", now),
            )
            con.commit()

        assert pre._step_inventory(dict(pre._project_row(str(root))))

        with closing(pre._connect()) as con:
            cache_counts = tuple(
                int(con.execute(f"SELECT count(*) FROM {table} WHERE root=?", (str(root),)).fetchone()[0])
                for table in ("module_cards", "project_cards", "hot_query_state", "task_capsules")
            )
            generation = int(con.execute("SELECT generation FROM projects WHERE root=?", (str(root),)).fetchone()[0])
        assert cache_counts == (1, 1, 1, 1)
        assert generation == 1
    finally:
        pre.close()


def test_dirty_and_untracked_files_still_use_byte_hash(tmp_path: Path):
    config = _config(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    tracked = root / "app.py"
    tracked.write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "app.py"], cwd=root, check=True, capture_output=True)
    tracked.write_text("value = 2\n", encoding="utf-8")
    (root / "new.py").write_text("value = 3\n", encoding="utf-8")
    tools = RepositoryTools(config)
    pre = ProjectPreprocessor(config, _Noop(), _Rag(), _Noop(), _Noop(), tools)
    calls = 0
    original_hash = tools._hash_file_only

    def counted_hash(path):
        nonlocal calls
        calls += 1
        return original_hash(path)

    tools._hash_file_only = counted_hash
    try:
        _insert_project_for_inventory(pre, root)
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        with closing(pre._connect()) as con:
            rows = con.execute(
                "SELECT path,needs_hash FROM file_refs WHERE root=? ORDER BY path",
                (str(root),),
            ).fetchall()
        assert [(r[0], r[1]) for r in rows] == [("app.py", 1), ("new.py", 1)]
        assert pre._step_hash(dict(pre._project_row(str(root))))
        assert calls == 2
    finally:
        pre.close()


def test_code_and_deterministic_reuse_blob_without_read(tmp_path: Path):
    config = _config(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "app.py").write_text("value = 1\n", encoding="utf-8")
    tools = RepositoryTools(config)
    code = CodeIndex(config, tools)
    deterministic = DeterministicEngine(config, tools, code)
    content_hash = "git:cached-blob"
    code._parse_blob_put(content_hash, "python", [], [], [])
    deterministic._fact_blob_put(content_hash, "python", [])
    tools._read_snapshot = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("cache hit must not read file"))
    try:
        code_result = code.update_files_batch(str(root), [("app.py", content_hash)])
        deterministic_result = deterministic.update_files_batch(str(root), [("app.py", content_hash)])
        assert code_result["success"] is True
        assert deterministic_result["success"] is True
    finally:
        pass


def test_rag_reuses_source_text_without_read(tmp_path: Path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    path = root / "app.py"
    path.write_text("def cached():\n    return 1\n", encoding="utf-8")
    services = _Noop()
    services.embed = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("embedding must be reused"))
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {}, "cpu_retrieval": {}, "workspace_cache": {},
            "rag": {"extensions": [".py"], "ignore_dirs": [], "chunk_chars": 4096, "chunk_overlap_chars": 0},
            "resilience": {"singleflight_wait_timeout_seconds": 2},
        },
        services,
        _Noop(),
    )
    text = path.read_text(encoding="utf-8")
    fragment = _fragment_hash(text)
    embedding_space = "test-embedding-space"
    route = {"language": "en", "model": "fixture", "backend": "fixture", "device": "cpu",
             "model_digest": "verified-fixture-digest"}
    from local_ai_hub.cache import stable_hash
    chunk_hash = stable_hash({"chunk_hash": fragment, "language": "en",
                              "route_id": store._document_route_id(route)})
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
                ("old", "old.py", 0, chunk_hash, text, "[1,0]", embedding_space),
        )
        con.commit()
    monkeypatch.setattr(Path, "read_bytes", lambda _self: (_ for _ in ()).throw(AssertionError("source text override must avoid read")))
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_args, **_kwargs: route)
    monkeypatch.setattr(store, "_embedding_space_id", lambda *_args, **_kwargs: embedding_space)
    result = store.index_paths_step(
        str(root), workspace="new", paths=["app.py"], content_overrides={"app.py": text},
        document_languages={"app.py": "en"},
    )
    assert result["success"] is True
    assert result["reused_chunks"] == 1
