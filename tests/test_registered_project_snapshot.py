from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import local_ai_hub.registered_project_snapshot as snapshot_module
from local_ai_hub.registered_project_snapshot import registered_project_roots


def _preprocessor(tmp_path, rows):
    db_path = tmp_path / "projects.sqlite3"
    with sqlite3.connect(db_path) as con:
        con.execute("CREATE TABLE projects(root TEXT, registered_at REAL)")
        con.executemany("INSERT INTO projects(root, registered_at) VALUES (?, ?)", rows)

    def read_connection(*, deadline):
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        return con

    return SimpleNamespace(_read_connection=read_connection), db_path


def test_snapshot_reports_total_valid_rows_and_invalid_registrations(tmp_path):
    valid_root = str(tmp_path / "valid-project")
    preprocessor, _ = _preprocessor(
        tmp_path,
        [(valid_root, 10.0), ("relative-project", 20.0), (str(tmp_path / "bad-epoch"), float("nan"))],
    )

    snapshot = registered_project_roots(preprocessor, deadline=10**30)

    assert snapshot.complete is True
    assert snapshot.registered_count == 3
    assert tuple(row.root for row in snapshot.rows) == (valid_root,)
    assert snapshot.invalid_count == 2
    assert snapshot.revision is not None


def test_snapshot_revision_changes_when_registration_epoch_changes(tmp_path):
    root = str(tmp_path / "project")
    preprocessor, db_path = _preprocessor(tmp_path, [(root, 10.0)])
    before = registered_project_roots(preprocessor, deadline=10**30)
    with sqlite3.connect(db_path) as con:
        con.execute("UPDATE projects SET registered_at = ? WHERE root = ?", (11.0, root))

    after = registered_project_roots(preprocessor, deadline=10**30)

    assert before.complete is True
    assert after.complete is True
    assert before.revision != after.revision


def test_snapshot_deadline_returns_partial_rows_without_claiming_complete(monkeypatch, tmp_path):
    first = str(tmp_path / "first")
    second = str(tmp_path / "second")
    preprocessor, _ = _preprocessor(tmp_path, [(first, 10.0), (second, 20.0)])
    ticks = iter((1.0, 2.0, 6.0, 6.1))
    monkeypatch.setattr(snapshot_module, "time", SimpleNamespace(monotonic=lambda: next(ticks)))

    snapshot = registered_project_roots(preprocessor, deadline=5.0)

    assert snapshot.complete is False
    assert snapshot.registered_count == 2
    assert tuple(row.root for row in snapshot.rows) == (first,)
    assert snapshot.revision is None
