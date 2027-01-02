import ast
from contextlib import closing
import hashlib
import inspect
import os
from pathlib import Path
import sqlite3
import textwrap

from types import SimpleNamespace

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.app_runtime import AppRuntimeMixin
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin
from local_ai_hub.repo_tools import RepositoryTools


def _capture_owner(root, pipeline):
    owner = object.__new__(PreprocessCardStoreMixin)
    owner.config = {
        "training_capture": {
            "enabled": True,
            "mode": "personal",
            "personal_roots": [str(root)],
        }
    }
    owner.model_pipeline = pipeline
    owner.registry_path = root.parent / "project-registry.sqlite"
    with closing(sqlite3.connect(owner.registry_path)) as con, con:
        con.execute(
            "CREATE TABLE projects (root TEXT PRIMARY KEY, registered_at REAL NOT NULL, "
            "paused INTEGER NOT NULL DEFAULT 0, last_error TEXT)"
        )
        con.execute(
            "INSERT INTO projects(root, registered_at, paused, last_error) VALUES(?, 1, 0, NULL)",
            (os.path.normcase(str(root.resolve())),),
        )
    owner._read_connection = lambda *, deadline: sqlite3.connect(owner.registry_path)
    return owner


def test_capture_rejects_unregistered_or_inactive_registered_root(tmp_path):
    root = tmp_path / "synthetic-project"
    source_path = root / "src" / "module.py"
    source_path.parent.mkdir(parents=True)
    source_path.write_text("def example(): return True\n", encoding="utf-8")
    pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    owner = _capture_owner(root, pipeline)
    owner.config["training_capture"]["personal_roots"] = [str(root)]

    with closing(sqlite3.connect(owner.registry_path)) as con, con:
        con.execute("UPDATE projects SET paused=1 WHERE root=?", (os.path.normcase(str(root.resolve())),))
    args = (
        str(root), {"path": "src/module.py"}, "f" * 64, {"summary": "Synthetic"},
        "fixture@r1", hashlib.sha256(source_path.read_bytes()).hexdigest(),
    )
    assert owner._capture_preprocessing_training_example(*args) is None

    with closing(sqlite3.connect(owner.registry_path)) as con, con:
        con.execute("DELETE FROM projects WHERE root=?", (os.path.normcase(str(root.resolve())),))
    assert owner._capture_preprocessing_training_example(*args) is None
    assert pipeline.list_records(retrieval_authorized=True) == []


def test_authorized_current_file_card_enters_raw_pipeline_and_teacher_queue(tmp_path, monkeypatch):
    root = tmp_path / "personal"
    source_path = root / "src" / "module.py"
    source_path.parent.mkdir(parents=True)
    source_text = "def reserve():\n    return True\n"
    source_path.write_text(source_text, encoding="utf-8")
    source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
    pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    owner = _capture_owner(root, pipeline)
    monkeypatch.setattr("local_ai_hub.retrieval_candidates.retrieval_project_group_id", lambda _root: "a" * 64)

    captured = owner._capture_preprocessing_training_example(
        str(root),
        {"path": "src/module.py"},
        "f" * 64,
        {"summary": "Defines reserve behavior.", "symbols": ["reserve"]},
        "preprocess-fixture-model@revision",
        source_hash,
    )

    assert captured is not None
    record = pipeline.get_record(captured["record_id"], retrieval_authorized=True)
    assert record["stage"] == "raw"
    assert record["task_types"] == ["preprocessing"]
    assert record["sample"]["group_id"] == "a" * 64
    assert record["sample"]["provenance"]["group_id_scheme"] == "project-id-sha256-v1"
    assert record["sample"]["input"]["source"] == source_text
    assert record["sample"]["result"]["summary"] == "Defines reserve behavior."
    assert record["sample"]["quality"] == {"status": "unreviewed"}
    newline_style = "C" if b"\r\n" in source_path.read_bytes() else "L"
    assert record["sample"]["provenance"]["source_newline_styles"] == newline_style * source_text.count("\n")
    claim = pipeline.claim_teacher_job(captured["queue_id"], "fixture-teacher")
    assert claim["task"] == "preprocessing"
    assert claim["record_id"] == captured["record_id"]


def test_preprocessing_clones_share_split_group_but_keep_source_ids_distinct(tmp_path, monkeypatch):
    from local_ai_hub import retrieval_candidates

    pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    captured = []
    roots = [tmp_path / f"clone-{index}" / "personal" for index in range(2)]
    for root in roots:
        (root / ".git").mkdir(parents=True)
    project_id = "11111111-1111-4111-8111-111111111111"
    project_ids = {root.resolve(): project_id for root in roots}
    monkeypatch.setattr(retrieval_candidates, "project_scope_id", lambda root: project_ids[Path(root).resolve()])
    monkeypatch.setattr(retrieval_candidates, "read_git_project_id", lambda root: project_ids[Path(root).resolve()])
    for index, source_text in enumerate((
        "def reserve_left(): return True\n",
        "def reserve_right(): return False\n",
    )):
        root = roots[index]
        source_path = root / "src" / "module.py"
        source_path.parent.mkdir(parents=True)
        source_path.write_text(source_text, encoding="utf-8")
        owner = _capture_owner(root, pipeline)
        captured.append(owner._capture_preprocessing_training_example(
            str(root),
            {"path": "src/module.py"},
            "c" * 64,
            {"summary": f"Synthetic fixture {index}."},
            "preprocess-fixture-model@revision",
            hashlib.sha256(source_path.read_bytes()).hexdigest(),
        ))

    assert all(item is not None for item in captured)
    records = [
        pipeline.get_record(item["record_id"], retrieval_authorized=True)
        for item in captured
    ]
    group_ids = [record["sample"]["group_id"] for record in records]
    assert group_ids[0] == group_ids[1]
    assert len(group_ids[0]) == 64
    assert all(
        record["sample"]["provenance"]["group_id_scheme"] == "project-id-sha256-v1"
        for record in records
    )
    assert len({record["sample"]["provenance"]["source_id"] for record in records}) == 2


def test_preprocessing_capture_fails_closed_without_enrolled_project_group(tmp_path, monkeypatch):
    root = tmp_path / "personal"
    source_path = root / "src" / "module.py"
    source_path.parent.mkdir(parents=True)
    source_path.write_text("def reserve(): return True\n", encoding="utf-8")
    pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    owner = _capture_owner(root, pipeline)

    def missing_identity(_root):
        raise ValueError("retrieval split requires an explicitly enrolled project identity")

    monkeypatch.setattr(
        "local_ai_hub.retrieval_candidates.retrieval_project_group_id",
        missing_identity,
    )
    captured = owner._capture_preprocessing_training_example(
        str(root),
        {"path": "src/module.py"},
        "c" * 64,
        {"summary": "Synthetic fixture."},
        "preprocess-fixture-model@revision",
        hashlib.sha256(source_path.read_bytes()).hexdigest(),
    )

    assert captured is None
    assert pipeline.list_records(retrieval_authorized=True) == []


def test_stored_file_card_uses_shared_capture_hook(tmp_path, monkeypatch):
    root = tmp_path / "personal"
    source_path = root / "src" / "module.py"
    source_path.parent.mkdir(parents=True)
    source_text = "def reserve():\n    return True\n"
    source_path.write_text(source_text, encoding="utf-8")
    source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
    pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    owner = _capture_owner(root, pipeline)
    monkeypatch.setattr("local_ai_hub.retrieval_candidates.retrieval_project_group_id", lambda _root: "a" * 64)
    con = sqlite3.connect(tmp_path / "cards.sqlite")
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE file_refs (
            root TEXT NOT NULL, path TEXT NOT NULL, content_hash TEXT NOT NULL,
            card_key TEXT, updated_at REAL NOT NULL
        );
        CREATE TABLE content_cards (
            card_key TEXT PRIMARY KEY, content_hash TEXT NOT NULL, model TEXT NOT NULL,
            analyzer_version TEXT NOT NULL, card_json TEXT NOT NULL, created_at REAL NOT NULL,
            accessed_at REAL NOT NULL, hits INTEGER NOT NULL
        );
    """)
    con.execute(
        "INSERT INTO file_refs(root,path,content_hash,card_key,updated_at) VALUES(?,?,?,?,?)",
        (str(root), "src/module.py", source_hash, None, 1.0),
    )
    item = con.execute("SELECT * FROM file_refs WHERE path=?", ("src/module.py",)).fetchone()
    owner._write_retry = lambda action: action(con)
    try:
        assert owner._store_file_card(
            str(root), item, "f" * 64,
            {"summary": "Defines reserve behavior.", "symbols": ["reserve"]},
            "preprocess-fixture-model@revision",
        )
        records = pipeline.list_records(retrieval_authorized=True, task_type="preprocessing")
        assert len(records) == 1 and records[0]["stage"] == "raw"
    finally:
        con.close()


def test_preprocessing_capture_fails_closed_for_unapproved_root_secrets_and_changed_source(tmp_path):
    root = tmp_path / "personal"
    source_path = root / "src" / "module.py"
    source_path.parent.mkdir(parents=True)
    source_path.write_text("def reserve(): return True\n", encoding="utf-8")
    source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
    pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    owner = _capture_owner(root, pipeline)
    args = (str(root), {"path": "src/module.py"}, "f" * 64)

    owner.config["training_capture"]["personal_roots"] = []
    assert owner._capture_preprocessing_training_example(
        *args, {"summary": "safe"}, "preprocess-fixture-model", source_hash
    ) is None

    owner.config["training_capture"]["personal_roots"] = [str(root)]
    assert owner._capture_preprocessing_training_example(
        *args, {"summary": "api_key=SECRET_VALUE"}, "preprocess-fixture-model", source_hash
    ) is None
    assert owner._capture_preprocessing_training_example(
        *args, {"summary": "safe"}, "preprocess-fixture-model", "0" * 64
    ) is None
    assert pipeline.list_records(retrieval_authorized=True) == []


def test_preprocessing_capture_rejects_excluded_and_sensitive_paths(tmp_path):
    root = tmp_path / "personal"
    root.mkdir()
    pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    owner = _capture_owner(root, pipeline)
    excluded_paths = ("docs/module.py", ".private/module.py", "src/api_key.py")

    for index, relative_path in enumerate(excluded_paths):
        source_path = root / relative_path
        source_path.parent.mkdir(parents=True, exist_ok=True)
        source_path.write_text("def reserve(): return True\\n", encoding="utf-8")
        source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
        captured = owner._capture_preprocessing_training_example(
            str(root), {"path": relative_path}, str(index) * 64,
            {"summary": "safe"}, "preprocess-fixture-model", source_hash,
        )
        assert captured is None

    assert pipeline.list_records(retrieval_authorized=True) == []


def test_preprocessor_constructor_wires_model_pipeline_to_training_capture(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.retrieval_candidates.retrieval_project_group_id", lambda _root: "a" * 64)
    root = tmp_path / "personal"
    source_path = root / "src" / "module.py"
    source_path.parent.mkdir(parents=True)
    source_text = "def reserve():\n    return True\n"
    source_path.write_text(source_text, encoding="utf-8")
    source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
    pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False},
        "training_capture": {
            "enabled": True,
            "mode": "personal",
            "personal_roots": [str(root)],
        },
    }
    preprocessor = ProjectPreprocessor(
        config,
        None,
        None,
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        None,
        RepositoryTools(config),
        model_pipeline=pipeline,
    )
    try:
        con = preprocessor._connect()
        try:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                "VALUES(?,?,'queued','inventory',1,1)",
                (os.path.normcase(preprocessor._root(str(root))), str(root)),
            )
            con.commit()
        finally:
            con.close()
        captured = preprocessor._capture_preprocessing_training_example(
            str(root),
            {"path": "src/module.py"},
            "f" * 64,
            {"summary": "Defines reserve behavior.", "symbols": ["reserve"]},
            "preprocess-fixture-model@revision",
            source_hash,
        )

        assert captured is not None
        record = pipeline.get_record(captured["record_id"], retrieval_authorized=True)
        assert record["sample"]["input"]["source"] == source_text
        assert record["sample"]["result"]["summary"] == "Defines reserve behavior."
    finally:
        preprocessor.close()


def test_app_runtime_passes_model_pipeline_to_preprocessor():
    runtime_tree = ast.parse(textwrap.dedent(inspect.getsource(AppRuntimeMixin.__init__)))
    preprocessor_calls = [
        node for node in ast.walk(runtime_tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "ProjectPreprocessor"
    ]

    assert len(preprocessor_calls) == 1
    pipeline_arguments = [
        keyword.value for call in preprocessor_calls for keyword in call.keywords
        if keyword.arg == "model_pipeline"
    ]
    assert len(pipeline_arguments) == 1
    argument = pipeline_arguments[0]
    assert isinstance(argument, ast.Attribute)
    assert argument.attr == "model_pipeline"
    assert isinstance(argument.value, ast.Name)
    assert argument.value.id == "self"
