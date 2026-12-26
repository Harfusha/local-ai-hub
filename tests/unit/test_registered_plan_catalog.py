import hashlib
import json
import sqlite3
import time
from types import SimpleNamespace
import pytest

from local_ai_hub.registered_project_snapshot import registered_project_roots
from local_ai_hub import registered_plan_catalog as catalog
from local_ai_hub.repo_plan.storage import RepoPlanStorage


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
