import hashlib
import json
import sqlite3
import time
from pathlib import Path
from contextlib import nullcontext
from types import SimpleNamespace
import pytest

from local_ai_hub.registered_project_snapshot import registered_project_roots
from local_ai_hub import registered_plan_catalog as catalog
from local_ai_hub.repo_plan.storage import RepoPlanStorage


def test_registered_root_snapshot_counts_in_one_statement(tmp_path):
    statements = []

    def connect(**_kwargs):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
        con.executemany("INSERT INTO projects VALUES (?,?)", [(str(tmp_path / "a"), 1), ("relative", 2)])
        con.set_trace_callback(statements.append)
        return con

    snapshot = registered_project_roots(SimpleNamespace(_read_connection=connect), deadline=time.monotonic() + 2, count_partial=False)
    assert snapshot.complete and snapshot.registered_count == 2 and snapshot.invalid_count == 1
    assert len(snapshot.rows) == 1
    assert statements == ["SELECT root,registered_at FROM projects ORDER BY root"]


@pytest.mark.parametrize("count_partial", [True, False])
def test_registered_root_snapshot_preserves_partial_count_contract(tmp_path, monkeypatch, count_partial):
    from local_ai_hub import registered_project_snapshot as snapshot_module

    def connect(**_kwargs):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
        con.executemany("INSERT INTO projects VALUES (?,?)", [(str(tmp_path / "a"), 1), (str(tmp_path / "b"), 2)])
        return con

    clock = iter((0, 0, 2))
    monkeypatch.setattr(snapshot_module, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    result = registered_project_roots(SimpleNamespace(_read_connection=connect), deadline=1, count_partial=count_partial)
    assert not result.complete and result.revision is None and len(result.rows) == 1
    assert result.registered_count == (2 if count_partial else None)


def test_registered_root_snapshot_is_metadata_only_and_epoch_bound(tmp_path):
    roots = [str((tmp_path / name).resolve()) for name in ("b", "a")]
    def make(epoch):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL, private_text TEXT)")
        con.executemany("INSERT INTO projects VALUES(?,?,?)", [(roots[0], epoch, "ignore"), (roots[1], 2, "ignore")])
        return SimpleNamespace(_read_connection=lambda **kwargs: con)
    first = registered_project_roots(make(1), deadline=time.monotonic() + 1)
    second = registered_project_roots(make(3), deadline=time.monotonic() + 1)
    assert first.complete and first.registered_count == 2
    assert [row.root for row in first.rows] == sorted(roots)
    assert first.revision != second.revision


def test_invalid_registration_does_not_block_valid_catalog_pages(tmp_path):
    roots = [str((tmp_path / name).resolve()) for name in ("a", "b")]
    for root in roots:
        Path(root).mkdir()

    def connect(**_kwargs):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
        con.executemany("INSERT INTO projects VALUES (?,?)", [(roots[0], 1), (roots[1], 2), ("relative", 3)])
        return con

    preprocessor = SimpleNamespace(_read_connection=connect)
    snapshot = registered_project_roots(preprocessor, deadline=time.monotonic() + 2)
    assert snapshot.complete and snapshot.invalid_count == 1 and len(snapshot.rows) == 2
    config = {"security": {"allowed_roots": roots}}
    status, first = catalog.build_plan_catalog(config, preprocessor, page_size=1)
    assert status == 200 and first["partial"] and first["registry_invalid_count"] == 1
    assert first["registry_unknown_count"] == 0 and first["next_root_offset"] == 1
    status, second = catalog.build_plan_catalog(config, preprocessor, page_size=1, root_offset=1,
                                                registry_revision=first["registry_revision"])
    assert status == 200 and second["projects"][0]["root"] == roots[1]
    assert second["next_root_offset"] is None
    from local_ai_hub.registered_operation_inventory import _authorized_scope
    authorized, scope = _authorized_scope(SimpleNamespace(config=config, preprocessor=preprocessor),
                                          deadline=time.monotonic() + 2)
    assert set(authorized) == set(roots)
    assert scope["invalid_count"] == scope["excluded_count"] == 1
    assert scope["unchecked_count"] == 0 and scope["partial"]


def test_catalog_can_continue_beyond_legacy_registry_cap(tmp_path, monkeypatch):
    roots = [str(tmp_path / f"project_{i:05d}") for i in range(4100)]

    def connect(**_kwargs):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
        con.executemany("INSERT INTO projects VALUES (?, 1)", ((root,) for root in roots))
        return con

    preprocessor = SimpleNamespace(_read_connection=connect)
    snapshot = registered_project_roots(preprocessor, deadline=time.monotonic() + 5)
    assert snapshot.complete and len(snapshot.rows) == 4100
    monkeypatch.setattr(catalog, "authorized_repository_root", lambda _config, root: root)
    monkeypatch.setattr(catalog, "_root_catalog", lambda root, **_kw: (
        {"root": root, "state": "loaded", "partial": False, "next_plan_offset": None}, 0))
    status, page = catalog.build_plan_catalog({}, preprocessor, root_offset=4097,
                                              registry_revision=snapshot.revision, page_size=2)
    assert status == 200 and page["next_root_offset"] == 4099
    assert page["projects"][0]["root"] == roots[4097]
    assert catalog.plan_catalog_query({"root_offset": ["4097"], "registry_revision": [snapshot.revision]})[0] == 4097
    from local_ai_hub.operation_contracts import validate_operation_arguments
    assert validate_operation_arguments("local_ai_coord", "plan_catalog", {
        "offset": 4097, "state_revision": snapshot.revision}) is None


def test_catalog_scans_large_directory_and_accepts_late_plan_cursor(tmp_path, monkeypatch):
    import local_ai_hub.repo_plan.storage as storage_module
    from local_ai_hub.operation_contracts import validate_operation_arguments

    directory = tmp_path / ".local-ai-hub" / "plans"
    directory.mkdir(parents=True)
    info = SimpleNamespace(st_dev=1, st_ino=1, st_mode=1, st_size=1, st_mtime_ns=1, st_ctime_ns=1)
    entries = [SimpleNamespace(name=f"other_{i}") for i in range(4100)]
    entries += [SimpleNamespace(name=f"plan_{i:05d}.plan.json", stat=lambda **_kw: info) for i in range(4100)]
    monkeypatch.setattr(storage_module.os, "scandir", lambda _path: nullcontext(iter(entries)))
    storage = RepoPlanStorage(tmp_path)
    names, partial, revision = storage.catalog_plan_snapshot(".local-ai-hub/plans", deadline=time.monotonic() + 5,
                                                             scan_limit=None)
    assert not partial and len(names) == 4100 and revision
    assert catalog.plan_catalog_query({"root_offset": ["0"], "registry_revision": ["a" * 64],
                                       "plan_offset": ["4097"], "plan_revision": [revision]})[2] == 4097
    assert validate_operation_arguments("local_ai_coord", "plan_catalog", {
        "state_revision": "a" * 64, "plan_offset": 4097, "plan_revision": revision}) is None
    def read_plan(relative):
        plan_id = Path(relative).name.removesuffix(".plan.json")
        return json.dumps({"schema_version": 1, "id": plan_id, "title": "Fixture",
                           "lifecycle": "active", "tasks": {}}).encode()
    monkeypatch.setattr(storage, "read_catalog_plan_bytes", read_plan)
    workspace = SimpleNamespace(repo_root=tmp_path, plans_dir=directory, storage=storage)
    monkeypatch.setattr(catalog, "RepoPlanWorkspace", lambda *_args, **_kw: workspace)
    row, reads = catalog._root_catalog(str(tmp_path), deadline=time.monotonic() + 5, limit=2,
                                       plan_offset=4097, plan_revision=revision)
    assert reads == 2 and row["next_plan_offset"] == 4099
    assert [plan["id"] for plan in row["plans"]] == ["plan_04097", "plan_04098"]


def test_secure_plan_catalog_read_creates_no_intent_or_lock_directory(tmp_path):
    plans = tmp_path / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    file = plans / "plan_a.plan.json"
    # Deliberately only valid catalog fields, not a fully executable plan.
    raw = json.dumps({"schema_version": 1, "id": "plan_a", "title": "Synthetic",
                      "lifecycle": "active", "tasks": {"task_a": {"private": "do not return"}},
                      "description": "private description"}).encode()
    file.write_bytes(raw)
    storage = RepoPlanStorage(tmp_path)
    names, partial = storage.catalog_plan_names(".local-ai-hub/plans", deadline=time.monotonic() + 1, scan_limit=32)
    assert names == [file.name] and not partial
    metadata = catalog._plan_metadata(storage.read_catalog_plan_bytes(".local-ai-hub/plans/" + file.name))
    assert metadata == {"id": "plan_a", "title": "Synthetic", "lifecycle": "active",
                        "task_count": 1, "file_revision": hashlib.sha256(raw).hexdigest()}
    assert not (tmp_path / ".local-ai-hub" / "local").exists()


def test_missing_catalog_never_creates_workspace_directories(tmp_path):
    storage = RepoPlanStorage(tmp_path)
    with pytest.raises(FileNotFoundError):
        storage.catalog_plan_names(".local-ai-hub/plans", deadline=time.monotonic() + 1, scan_limit=32)
    assert not (tmp_path / ".local-ai-hub").exists()


def test_missing_registered_root_is_visible_only_under_authorized_ancestor(tmp_path):
    allowed = tmp_path / "allowed"
    denied = tmp_path / "denied"
    allowed.mkdir()
    denied.mkdir()
    missing = allowed / "missing"
    hidden = denied / "missing"

    def connect(**_kwargs):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL)")
        con.executemany("INSERT INTO projects VALUES (?, 1)", [(str(missing),), (str(hidden),)])
        return con

    status, page = catalog.build_plan_catalog({"security": {"allowed_roots": [str(allowed)]}},
                                              SimpleNamespace(_read_connection=connect))
    assert status == 200 and page["unavailable_count"] == 2 and page["partial"]
    assert [row["root"] for row in page["projects"]] == [str(missing)]
    assert page["projects"][0]["state"] == "unavailable"
    assert not missing.exists() and not hidden.exists()


def test_catalog_deadline_defers_root_without_skipping_it(tmp_path, monkeypatch):
    from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot

    root = str(tmp_path.resolve())
    row, reads = catalog._root_catalog(root, deadline=time.monotonic() - 1, limit=1)
    assert row["budget_deferred"] and reads == 0
    snapshot = RegisteredProjectSnapshot(1, (RegisteredProjectRow(root, 1.0),), True, "a" * 64)
    monkeypatch.setattr(catalog, "registered_project_roots", lambda *_a, **_kw: snapshot)
    monkeypatch.setattr(catalog, "_root_catalog", lambda *_a, **_kw: (row, 0))
    status, page = catalog.build_plan_catalog({"security": {"allowed_roots": [root]}}, object())
    assert status == 503
    assert page["error_code"] == "catalog_observation_unavailable"
    assert page["retryable"] is True


def test_catalog_distinguishes_unreadable_from_invalid_and_empty(tmp_path, monkeypatch):
    plans = tmp_path / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    (plans / "plan_a.plan.json").write_bytes(b"not json")
    (plans / "plan_b.plan.json").write_bytes(b"unavailable")
    original = RepoPlanStorage.read_catalog_plan_bytes

    def read(storage, relative):
        if relative.endswith("plan_b.plan.json"):
            raise PermissionError("private path")
        return original(storage, relative)

    monkeypatch.setattr(RepoPlanStorage, "read_catalog_plan_bytes", read)
    row, _ = catalog._root_catalog(str(tmp_path.resolve()), deadline=time.monotonic() + 5, limit=10)
    assert row["partial"] and row["invalid_plan_count"] == 1
    assert row["unreadable_plan_count"] == 1 and row["plans"] == []
    assert "private path" not in json.dumps(row)


@pytest.mark.parametrize("query", [
    {"root": ["foreign"]}, {"root_offset": ["-1"]}, {"root_offset": ["1"]},
    {"root_offset": ["1", "2"]}, {"registry_revision": ["invalid"]},
])
def test_rootless_catalog_rejects_fake_root_or_ambiguous_pagination(query):
    with pytest.raises(ValueError):
        catalog.plan_catalog_query(query)


def test_duplicate_metadata_json_refused():
    with pytest.raises(Exception):
        catalog._plan_metadata(b'{"schema_version":1,"id":"plan_a","id":"plan_b","title":"T","lifecycle":"active","tasks":{}}')


def test_global_catalog_paging_never_returns_denied_root_or_fake_complete(tmp_path, monkeypatch):
    from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot
    allowed = tmp_path / "authorized"
    denied = tmp_path / "foreign"
    allowed.mkdir(); denied.mkdir()
    roots = [str(allowed.resolve()), str(denied.resolve())]
    snap = RegisteredProjectSnapshot(2, tuple(RegisteredProjectRow(root, 1.) for root in roots), True, "a"*64)
    # Positional preprocessor argument is deliberately not a source of authority.
    monkeypatch.setattr(catalog, "registered_project_roots", lambda pre, **kwargs: snap)
    monkeypatch.setattr(catalog, "_root_catalog", lambda root, **kwargs: ({"root":root,"state":"loaded","partial":False,"plans":[]}, 0))
    status, result = catalog.build_plan_catalog({"security":{"allowed_roots":[roots[0]]}}, object())
    assert status == 200 and result["registered_count"] == 2
    assert result["checked_count"] == 1 and result["excluded_count"] == 1 and result["partial"]
    assert roots[1] not in json.dumps(result)
    status, changed = catalog.build_plan_catalog({}, object(), root_offset=1, registry_revision="b"*64)
    assert status == 409 and changed["error_code"] == "catalog_changed"



def test_catalog_root_handoff_rejects_each_redirect_before_scope_reads(tmp_path, monkeypatch):
    from local_ai_hub import project_config
    from local_ai_hub.repo_plan import workspace, storage
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError

    expected = tmp_path / "authorized"
    foreign = tmp_path / "foreign"
    expected.mkdir()
    foreign.mkdir()
    expected = expected.resolve()
    foreign = foreign.resolve()

    def forbidden(*args, **kwargs):
        pytest.fail("redirected root must be rejected before this read")

    with monkeypatch.context() as patch:
        patch.setattr(workspace, "Path", lambda _path: SimpleNamespace(resolve=lambda: foreign))
        patch.setattr(workspace, "resolve_project_config", forbidden)
        with pytest.raises(RepoPlanValidationError, match="Authorized repository root changed"):
            workspace.RepoPlanWorkspace(expected, expected_canonical_root=expected)

    with monkeypatch.context() as patch:
        patch.setattr(project_config, "Path", lambda _path: SimpleNamespace(
            expanduser=lambda: SimpleNamespace(resolve=lambda **_kw: foreign)
        ))
        patch.setattr(project_config, "_git_common_dir", forbidden)
        with pytest.raises(project_config.ProjectConfigError, match="root_identity_changed"):
            project_config.resolve_project_config(expected, expected_canonical_root=expected)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "Path", lambda _path: SimpleNamespace(resolve=lambda: foreign))
        patch.setattr(storage, "validate_repo_path", forbidden)
        with pytest.raises(RepoPlanValidationError, match="Authorized repository root changed"):
            storage.RepoPlanStorage(expected, expected_canonical_root=expected)


def test_catalog_refuses_returned_scope_mismatch_and_pin_failure(tmp_path, monkeypatch):
    from contextlib import contextmanager, nullcontext

    expected = tmp_path.resolve()
    foreign = expected.parent / "foreign"
    fake_storage = SimpleNamespace(
        repo_root=foreign,
        catalog_plan_names=lambda *_a, **_kw: pytest.fail("foreign catalog scan"),
    )
    monkeypatch.setattr(catalog, "RepoPlanWorkspace", lambda *_a, **_kw: SimpleNamespace(
        repo_root=expected, storage=fake_storage,
    ))
    monkeypatch.setattr(catalog, "_pin_windows_write_directories", lambda *_a, **_kw: nullcontext())
    row, reads = catalog._root_catalog(str(expected), deadline=time.monotonic() + 1, limit=1)
    assert row["state"] == "unavailable" and row["plans"] == [] and reads == 0

    @contextmanager
    def unavailable(*_a, **_kw):
        raise OSError("synthetic pin unavailable")
        yield
    monkeypatch.setattr(catalog, "_pin_windows_write_directories", unavailable)
    monkeypatch.setattr(catalog, "RepoPlanWorkspace", lambda *_a, **_kw: pytest.fail("workspace opened without pin"))
    row, reads = catalog._root_catalog(str(expected), deadline=time.monotonic() + 1, limit=1)
    assert row["state"] == "unavailable" and reads == 0


def test_catalog_expected_root_stable_read_no_workspace_initialization(tmp_path, monkeypatch):
    from local_ai_hub import project_config

    # Synthetic directory with no Git command, no model, no real project.
    monkeypatch.setattr(project_config, "_git_common_dir", lambda _root: None)
    root = tmp_path.resolve()
    plans = root / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    raw = json.dumps({"schema_version": 1, "id": "plan_a", "title": "Synthetic",
                      "lifecycle": "active", "tasks": {}}).encode()
    (plans / "plan_a.plan.json").write_bytes(raw)
    row, reads = catalog._root_catalog(str(root), deadline=time.monotonic() + 3, limit=1)
    assert row["state"] == "loaded" and reads == 1
    assert row["plans"][0]["file_revision"] == hashlib.sha256(raw).hexdigest()
    assert not (root / ".local-ai-hub" / "local").exists()
