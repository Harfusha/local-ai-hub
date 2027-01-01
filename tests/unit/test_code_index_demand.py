from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.code_index_demand import one_hop_related_files
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.preprocess import ProjectPreprocessor
from contextlib import closing
from types import SimpleNamespace
import sqlite3
import threading
import hashlib
import json

import pytest


def test_evidence_demand_is_root_scoped_and_counts_real_usage(tmp_path):
    store = EvidenceStore(tmp_path / "state")
    root_a_path = tmp_path / "a"
    root_b_path = tmp_path / "b"
    root_a_path.mkdir()
    root_b_path.mkdir()
    for root, name in ((root_a_path, "a.py"), (root_a_path, "b.py"), (root_b_path, "foreign.py")):
        (root / name).write_text("", encoding="utf-8")
    root_a = str(root_a_path)
    root_b = str(root_b_path)
    a = {"path": "a.py", "text": "a", "content_hash": "hash-a"}
    b = {"path": "b.py", "text": "b", "content_hash": "hash-b"}
    store.put(root_a, a)
    store.put(root_a, a)
    store.put(root_a, b)
    store.put(root_b, {"path": "foreign.py", "text": "foreign", "content_hash": "hash-c"})
    rows = store.recent_paths(root_a, limit=10)
    assert {row["path"] for row in rows} == {"a.py", "b.py"}
    assert next(row for row in rows if row["path"] == "a.py")["uses"] == 2
    assert all("text" not in row for row in rows)


def test_one_hop_python_imports_does_not_recurse_or_escape_eligible_paths(tmp_path):
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "a.py").write_text("from . import b\n", encoding="utf-8")
    (package / "b.py").write_text("from . import c\n", encoding="utf-8")
    (package / "c.py").write_text("VALUE = 1\n", encoding="utf-8")
    eligible = {"pkg/a.py", "pkg/b.py", "pkg/c.py"}
    neighbors = one_hop_related_files(tmp_path, ["pkg/a.py"], eligible, RepositoryTools({}))
    assert neighbors == ["pkg/b.py"]
    assert one_hop_related_files(tmp_path, ["pkg/a.py"], {"pkg/a.py", "pkg/c.py"}, RepositoryTools({})) == []


def test_one_hop_follows_local_javascript_and_php_imports_once(tmp_path):
    (tmp_path / "src/lib").mkdir(parents=True)
    (tmp_path / "app/lib").mkdir(parents=True)
    (tmp_path / "src/main.js").write_text('import { boot } from "./lib/boot";\n', encoding="utf-8")
    (tmp_path / "src/lib/boot.js").write_text('import "./leaf.js";\n', encoding="utf-8")
    (tmp_path / "src/lib/leaf.js").write_text("export const leaf = true;\n", encoding="utf-8")
    (tmp_path / "app/main.php").write_text(
        "<?php require_once __DIR__ . '/lib/bootstrap.php';\n", encoding="utf-8"
    )
    (tmp_path / "app/lib/bootstrap.php").write_text(
        "<?php require_once __DIR__ . '/leaf.php';\n", encoding="utf-8"
    )
    (tmp_path / "app/lib/leaf.php").write_text("<?php return true;\n", encoding="utf-8")
    eligible = {
        "src/main.js", "src/lib/boot.js", "src/lib/leaf.js",
        "app/main.php", "app/lib/bootstrap.php", "app/lib/leaf.php",
    }

    neighbors = one_hop_related_files(
        tmp_path, ["src/main.js", "app/main.php"], eligible, RepositoryTools({}),
    )

    assert neighbors == ["src/lib/boot.js", "app/lib/bootstrap.php"]
    assert one_hop_related_files(
        tmp_path, ["src/main.js", "app/main.php"], eligible, RepositoryTools({}), limit=1,
    ) == ["src/lib/boot.js"]


def test_one_hop_prefers_typescript_source_for_nodenext_js_import(tmp_path):
    (tmp_path / "src/lib").mkdir(parents=True)
    (tmp_path / "src/main.ts").write_text('import { client } from "./lib/client.js";\n', encoding="utf-8")
    (tmp_path / "src/lib/client.ts").write_text("export const client = true;\n", encoding="utf-8")
    (tmp_path / "src/lib/client.js").write_text("export const generated = true;\n", encoding="utf-8")
    eligible = {"src/main.ts", "src/lib/client.ts", "src/lib/client.js"}

    neighbors = one_hop_related_files(tmp_path, ["src/main.ts"], eligible, RepositoryTools({}))

    assert neighbors == ["src/lib/client.ts"]


def test_one_hop_resolves_nested_rust_module_from_module_file(tmp_path):
    (tmp_path / "src/foo").mkdir(parents=True)
    (tmp_path / "src/foo.rs").write_text("mod bar;\n", encoding="utf-8")
    (tmp_path / "src/foo/bar.rs").write_text("pub fn run() {}\n", encoding="utf-8")
    eligible = {"src/foo.rs", "src/foo/bar.rs"}

    neighbors = one_hop_related_files(tmp_path, ["src/foo.rs"], eligible, RepositoryTools({}))

    assert neighbors == ["src/foo/bar.rs"]


@pytest.mark.parametrize("module_line", ["module example.test/inner", 'module\t"example.test/inner"'])
def test_one_hop_uses_nearest_go_module_for_package_paths(tmp_path, module_line):
    files = {
        "go.mod": "module example.test/outer\n",
        "outer.go": "package outer\n",
        "lib/value.go": "package lib\n",
        "apps/service/go.mod": module_line + "\n",
        "apps/service/service.go": "package service\n",
        "apps/service/lib/value.go": "package lib\n",
        "apps/service/cmd/main.go": (
            'package main\nimport (\n_ "example.test/inner"\n_ "example.test/inner/lib"\n'
            '_ "example.test/inner-other/lib"\n_ "example.test/outer/lib"\n)\n'
        ),
        "cmd/main.go": 'package main\nimport _ "example.test/outer"\n',
    }
    for relative, content in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    eligible = {path for path in files if path.endswith(".go")}
    repo_tools = RepositoryTools({})
    assert one_hop_related_files(tmp_path, ["apps/service/cmd/main.go"], eligible, repo_tools) == [
        "apps/service/service.go", "apps/service/lib/value.go",
    ]
    assert one_hop_related_files(tmp_path, ["cmd/main.go"], eligible, repo_tools) == ["outer.go"]


def test_one_hop_php_resolves_composer_autoload_and_dev_psr4_aliases(tmp_path):
    (tmp_path / "src/Services").mkdir(parents=True)
    (tmp_path / "src/Legacy").mkdir(parents=True)
    (tmp_path / "tests/Support").mkdir(parents=True)
    (tmp_path / "tests/Legacy").mkdir(parents=True)
    (tmp_path / "src/main.php").write_text(
        "<?php\n"
        "use App\\Services\\InvoiceService as Invoice;\n"
        "use Tests\\Support\\FakeClient as Client;\n",
        encoding="utf-8",
    )
    (tmp_path / "src/Services/InvoiceService.php").write_text("<?php\n", encoding="utf-8")
    (tmp_path / "src/Legacy/InvoiceService.php").write_text("<?php\n", encoding="utf-8")
    (tmp_path / "tests/Support/FakeClient.php").write_text("<?php\n", encoding="utf-8")
    (tmp_path / "tests/Legacy/FakeClient.php").write_text("<?php\n", encoding="utf-8")
    (tmp_path / "composer.json").write_text(
        json.dumps({
            "autoload": {"psr-4": {"App\\": "src/"}},
            "autoload-dev": {"psr-4": {"Tests\\Support\\": "tests/Support/"}},
        }),
        encoding="utf-8",
    )
    eligible = {
        "src/main.php",
        "src/Services/InvoiceService.php",
        "src/Legacy/InvoiceService.php",
        "tests/Support/FakeClient.php",
        "tests/Legacy/FakeClient.php",
    }

    neighbors = one_hop_related_files(
        tmp_path, ["src/main.php"], eligible, RepositoryTools({}),
    )

    assert neighbors == ["src/Services/InvoiceService.php", "tests/Support/FakeClient.php"]


def test_one_hop_php_resolves_grouped_and_comma_separated_class_imports(tmp_path):
    files = {
        "composer.json": json.dumps({"autoload": {"psr-4": {"App\\": "src/"}}}),
        "src/main.php": (
            "<?php\n"
            "use App\\Services\\{\n"
            "    InvoiceService as Invoice, // keep the alias; braces { } are commentary\n"
            "    Nested\\Client, function format, const MODE,\n"
            "};\n"
            "use App\\First as Primary /* lookup; keep the order */,\n    App\\Second;\n"
            "use function App\\helper, App\\other_helper;\n"
        ),
        "src/Services/InvoiceService.php": "<?php\n",
        "src/Services/Nested/Client.php": "<?php\n",
        "src/Services/format.php": "<?php\n",
        "src/Services/MODE.php": "<?php\n",
        "src/First.php": "<?php\n",
        "src/Second.php": "<?php\n",
        "src/helper.php": "<?php\n",
        "src/other_helper.php": "<?php\n",
    }
    for relative, content in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    neighbors = one_hop_related_files(tmp_path, ["src/main.php"], set(files), RepositoryTools({}))
    assert neighbors == [
        "src/Services/InvoiceService.php", "src/Services/Nested/Client.php", "src/First.php", "src/Second.php",
    ]


def test_one_hop_ignores_ambiguous_module_names(tmp_path):
    (tmp_path / "a.py").write_text("import duplicate\n", encoding="utf-8")
    for folder in ("first", "second"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "duplicate.py").write_text("pass\n", encoding="utf-8")
    eligible = {"a.py", "first/duplicate.py", "second/duplicate.py"}
    assert one_hop_related_files(tmp_path, ["a.py"], eligible, RepositoryTools({})) == []


def test_preprocessing_indexes_used_files_and_all_allowed_files(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    pkg = root / "pkg"
    pkg.mkdir()
    for name, content in (("a.py", "from . import b\n"), ("b.py", "from . import c\n"), ("c.py", "VALUE=1\n")):
        (pkg / name).write_text(content, encoding="utf-8")
    db = tmp_path / "pre.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,size INTEGER,mtime_ns INTEGER,needs_hash INTEGER)")
        con.executemany("INSERT INTO file_refs VALUES(?,?,?,?,?,0)",
                        [(str(root), f"pkg/{name}.py", name, (pkg / f"{name}.py").stat().st_size,
                          (pkg / f"{name}.py").stat().st_mtime_ns) for name in ("a", "b", "c")])
        con.commit()

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    class Index:
        def __init__(self):
            self.pending = []
            self.usage = []
            self.budget_checks = 0
        def prune(self, root, paths):
            return {"success": True}
        def record_usage(self, root, paths):
            self.usage.extend((root, item) for item in paths)
        def enforce_size_limit(self):
            self.budget_checks += 1
            return {"success": True, "within_budget": True}
        def files_needing_reindex(self, root, refs):
            return [item for item in refs if item not in self.pending]
        def update_files_batch(self, root, pending):
            self.pending.extend(pending)
            return {"files_processed": len(pending), "cached": 0}

    evidence = EvidenceStore(tmp_path / "state")
    evidence.put(str(root), {"path": "pkg/a.py", "text": "a", "content_hash": "a"})
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock, pre._stats_lock = threading.RLock(), threading.RLock()
    pre._connect, pre._stats = connect, {"code_index_files": 0}
    pre._missing_refs_checked_generations = {(str(root), 1)}
    pre._project_settings = lambda root: None
    pre._project_path_allowed = lambda *args, **kwargs: True
    pre._set_project = lambda *args, **kwargs: None
    pre._record_progress = lambda *args: None
    pre.cfg, pre.repo_tools, pre.code_index = {"code_index_files_per_step": 32}, RepositoryTools({}), Index()
    pre.services = SimpleNamespace(evidence_store=evidence)
    assert pre._step_code_index({"root": str(root), "generation": 1})
    assert {path for path, _ in pre.code_index.pending} == {"pkg/a.py", "pkg/b.py", "pkg/c.py"}
    assert [(root, item["path"]) for root, item in pre.code_index.usage] == [(str(root), "pkg/a.py")]
    assert pre.code_index.budget_checks == 0


def test_existing_only_reindex_selection_does_not_admit_new_paths(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    indexed = root / "used.py"
    unindexed = root / "new.py"
    indexed.write_text("def used(): return 1\n", encoding="utf-8")
    unindexed.write_text("def new(): return 1\n", encoding="utf-8")
    code_index = CodeIndex(
        {"server": {"state_dir": str(tmp_path / "state")}}, RepositoryTools({})
    )
    first_hash = hashlib.sha256(indexed.read_bytes()).hexdigest()
    assert code_index.update_file(str(root), "used.py", first_hash)["success"] is True

    pending = code_index.files_needing_reindex(
        str(root), [("used.py", "changed-hash"), ("new.py", "new-hash")],
        only_existing=True,
    )

    assert pending == [("used.py", "changed-hash")]


def test_code_index_allowed_paths_cache_reuses_and_invalidates_on_source_changes(tmp_path):
    from local_ai_hub.preprocess import _ensure_file_refs_revision_tracking

    root = tmp_path / "repo"
    package = root / "pkg"
    package.mkdir(parents=True)
    (package / "a.py").write_text("from . import b\n", encoding="utf-8")
    (package / "b.py").write_text("VALUE = 1\n", encoding="utf-8")
    root_s = str(root)
    db = tmp_path / "pre.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute(
            "CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,size INTEGER,needs_hash INTEGER)"
        )
        _ensure_file_refs_revision_tracking(con, allow_create=True)
        con.executemany(
            "INSERT INTO file_refs VALUES(?,?,?,?,0)",
            [(root_s, "pkg/a.py", "hash-a", 20), (root_s, "pkg/b.py", "hash-b", 20)],
        )
        con.commit()

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    class Index:
        def __init__(self):
            self.indexed = {}
            self.pruned = []
            self.batches = []

        def prune(self, _root, paths):
            allowed = set(paths)
            self.pruned.append(allowed)
            self.indexed = {path: digest for path, digest in self.indexed.items() if path in allowed}
            return {"success": True}

        def record_usage(self, *_args):
            return None

        def files_needing_reindex(self, _root, refs):
            return [(path, digest) for path, digest in refs if self.indexed.get(path) != digest]

        def update_files_batch(self, _root, pending):
            self.batches.extend(pending)
            self.indexed.update(pending)
            return {"files_processed": len(pending), "cached": 0}

    evidence = EvidenceStore(tmp_path / "state")
    evidence.put(root_s, {"path": "pkg/a.py", "text": "a", "content_hash": "hash-a"})
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock = threading.RLock()
    pre._stats_lock = threading.RLock()
    pre._connect = connect
    pre._stats = {"code_index_files": 0}
    pre._code_index_allowed_cache_lock = threading.Lock()
    pre._code_index_allowed_cache = {}
    pre._missing_refs_checked_generations = {(root_s, 1), (root_s, 2)}
    pre._project_settings = lambda _root: None
    path_checks = []
    pre._project_path_allowed = lambda _root, path, *_args, **_kwargs: path_checks.append(path) or True
    pre._set_project = lambda *_args, **_kwargs: None
    pre._record_progress = lambda *_args: None
    pre.cfg = {"code_index_files_per_step": 1}
    pre.repo_tools = RepositoryTools({})
    pre.code_index = Index()
    pre.services = SimpleNamespace(evidence_store=evidence)

    assert pre._step_code_index({"root": root_s, "generation": 1})
    (package / "a.py").write_text("from . import b, c\n", encoding="utf-8")
    (package / "c.py").write_text("VALUE = 2\n", encoding="utf-8")
    with closing(connect()) as con:
        con.execute("UPDATE file_refs SET content_hash='hash-a2' WHERE root=? AND path='pkg/a.py'", (root_s,))
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?,0)", (root_s, "pkg/c.py", "hash-c", 20))
        con.commit()
    assert pre._step_code_index({"root": root_s, "generation": 1})
    assert pre._step_code_index({"root": root_s, "generation": 1})
    assert pre._step_code_index({"root": root_s, "generation": 1})
    assert pre._step_code_index({"root": root_s, "generation": 1})

    (package / "b.py").unlink()
    (package / "a.py").write_text("from . import c\n", encoding="utf-8")
    with closing(connect()) as con:
        con.execute("UPDATE file_refs SET content_hash='hash-a3' WHERE root=? AND path='pkg/a.py'", (root_s,))
        con.execute("DELETE FROM file_refs WHERE root=? AND path='pkg/b.py'", (root_s,))
        con.commit()
    assert pre._step_code_index({"root": root_s, "generation": 2})
    assert pre._step_code_index({"root": root_s, "generation": 2})

    assert path_checks == ["pkg/a.py", "pkg/b.py", "pkg/a.py", "pkg/b.py", "pkg/c.py", "pkg/a.py", "pkg/c.py"]
    # Finish the pending unchanged suffix before revisiting changed and new
    # paths. A frequently edited seed must not starve its stable neighbors.
    assert pre.code_index.batches == [
        ("pkg/a.py", "hash-a"), ("pkg/b.py", "hash-b"),
        ("pkg/a.py", "hash-a2"), ("pkg/c.py", "hash-c"), ("pkg/a.py", "hash-a3"),
    ]
    assert pre.code_index.pruned == [
        {"pkg/a.py", "pkg/b.py"},
        {"pkg/a.py", "pkg/b.py", "pkg/c.py"},
        {"pkg/a.py", "pkg/c.py"},
    ]
    assert pre.code_index.indexed == {"pkg/a.py": "hash-a3", "pkg/c.py": "hash-c"}


def test_code_index_prunes_again_when_project_path_settings_change(tmp_path):
    from local_ai_hub.preprocess import _ensure_file_refs_revision_tracking
    from local_ai_hub.project_config import ProjectSettings

    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
    root_s = str(root)
    db = tmp_path / "pre.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute(
            "CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,size INTEGER,needs_hash INTEGER)"
        )
        _ensure_file_refs_revision_tracking(con, allow_create=True)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?,0)", (root_s, "a.py", "hash-a", 20))
        con.commit()

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    class Index:
        def __init__(self):
            self.indexed = {}
            self.prune_count = 0

        def prune(self, _root, paths):
            self.prune_count += 1
            allowed = set(paths)
            self.indexed = {path: digest for path, digest in self.indexed.items() if path in allowed}
            return {"success": True}

        def record_usage(self, *_args):
            return None

        def files_needing_reindex(self, _root, refs):
            return [(path, digest) for path, digest in refs if self.indexed.get(path) != digest]

        def update_files_batch(self, _root, pending):
            self.indexed.update(pending)
            return {"files_processed": len(pending), "cached": 0}

    evidence = EvidenceStore(tmp_path / "state")
    evidence.put(root_s, {"path": "a.py", "text": "a", "content_hash": "hash-a"})
    settings = [ProjectSettings()]
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock = threading.RLock()
    pre._stats_lock = threading.RLock()
    pre._connect = connect
    pre._stats = {"code_index_files": 0}
    pre._code_index_allowed_cache_lock = threading.Lock()
    pre._code_index_allowed_cache = {}
    pre._missing_refs_checked_generations = {(root_s, 1)}
    pre._project_settings = lambda _root: settings[0]
    pre._project_path_allowed = lambda _root, _path, current, *, size_bytes, **_kwargs: (
        current.max_file_size_bytes is None or size_bytes <= current.max_file_size_bytes
    )
    pre._set_project = lambda *_args, **_kwargs: None
    pre._record_progress = lambda *_args: None
    pre.cfg = {"code_index_files_per_step": 1}
    pre.repo_tools = RepositoryTools({})
    pre.code_index = Index()
    pre.services = SimpleNamespace(evidence_store=evidence)

    assert pre._step_code_index({"root": root_s, "generation": 1})
    assert pre.code_index.indexed == {"a.py": "hash-a"}
    settings[0] = ProjectSettings(max_file_size_bytes=10)
    assert pre._step_code_index({"root": root_s, "generation": 1})

    assert pre.code_index.prune_count == 2
    assert pre.code_index.indexed == {}
