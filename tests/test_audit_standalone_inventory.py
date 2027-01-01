import json
import sqlite3
from contextlib import closing

import pytest

from tools.audit_preprocess_inventory import standalone_inventory


def _databases(tmp_path, *, projects=(), documents=(), owners=(), receipts=None):
    database = tmp_path / "registry.sqlite3"
    rag_database = tmp_path / "rag.sqlite3"
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("CREATE TABLE projects(workspace TEXT)")
        con.executemany("INSERT INTO projects VALUES (?)", ((w,) for w in projects))
    with closing(sqlite3.connect(rag_database)) as con, con:
        con.execute("CREATE TABLE rag_documents(workspace TEXT, path TEXT)")
        con.execute("CREATE TABLE project_file_owners(workspace TEXT, path TEXT)")
        con.executemany("INSERT INTO rag_documents VALUES (?, ?)", documents)
        con.executemany("INSERT INTO project_file_owners VALUES (?, ?)", owners)
        if receipts is not None:
            con.execute("CREATE TABLE rag_original_sources(workspace TEXT, path TEXT)")
            con.executemany("INSERT INTO rag_original_sources VALUES (?, ?)", receipts)
    return database, rag_database


def _unverified(result):
    assert result["source_payload_verified"] is False
    assert result["activation_allowed"] is False
    assert result["coverage_verified"] is False
    serialized = json.dumps(result)
    for private in ("private-workspace", "private-path", "registered-private"):
        assert private not in serialized


def test_standalone_inventory_counts_legacy_unregistered_documents(tmp_path):
    database, rag_database = _databases(
        tmp_path, projects=("registered-private",),
        documents=(("private-workspace-1", "private-path-a"),
                   ("private-workspace-1", "private-path-b"),
                   ("private-workspace-2", "private-path-a"),
                   ("registered-private", "private-path-owned")),
        owners=(("registered-private", "private-path-owned"),),
    )
    result = standalone_inventory(database, rag_database)
    assert result["status"] == "observed"
    assert result["standalone_documents"] == 3
    assert result["standalone_workspaces"] == 2
    assert result["unregistered_documents"] == 3
    assert result["unregistered_workspaces"] == 2
    assert result["missing_origin_documents"] == 3
    assert result["receipt_table_present"] is False
    _unverified(result)


def test_standalone_inventory_empty_is_observed(tmp_path):
    database, rag_database = _databases(tmp_path)
    result = standalone_inventory(database, rag_database)
    assert result["status"] == "observed"
    assert result["standalone_documents"] == 0
    assert result["standalone_workspaces"] == 0
    assert result["missing_origin_documents"] == 0
    assert result["receipt_table_present"] is False
    _unverified(result)


def test_standalone_inventory_receipt_is_scoped_by_workspace_and_path(tmp_path):
    database, rag_database = _databases(
        tmp_path, projects=("registered-private",),
        documents=(("registered-private", "private-path-same"),
                   ("private-workspace-2", "private-path-same"),
                   ("registered-private", "private-path-owned")),
        owners=(("registered-private", "private-path-owned"),),
        receipts=(("registered-private", "private-path-same"),),
    )
    result = standalone_inventory(database, rag_database)
    assert result["status"] == "observed"
    assert result["standalone_documents"] == 2
    assert result["standalone_workspaces"] == 2
    assert result["unregistered_documents"] == 1
    assert result["unregistered_workspaces"] == 1
    assert result["missing_origin_documents"] == 1
    assert result["receipt_table_present"] is True
    _unverified(result)


@pytest.mark.parametrize("defect", ["projects_table", "documents_table", "owners_table",
                                    "duplicate_document", "duplicate_project", "deadline"])
def test_standalone_inventory_unknown_when_scope_cannot_be_proven(tmp_path, defect):
    workspace, path = "private-workspace-1", "private-path-a"
    database, rag_database = _databases(
        tmp_path,
        projects=(workspace, workspace) if defect == "duplicate_project" else (workspace,),
        documents=((workspace, path),) * (2 if defect == "duplicate_document" else 1),
    )
    if defect == "projects_table":
        with closing(sqlite3.connect(database)) as con, con:
            con.execute("DROP TABLE projects")
    elif defect in ("documents_table", "owners_table"):
        table = "rag_documents" if defect == "documents_table" else "project_file_owners"
        with closing(sqlite3.connect(rag_database)) as con, con:
            con.execute(f"DROP TABLE {table}")
    result = standalone_inventory(database, rag_database, seconds=0 if defect == "deadline" else 5)
    assert result["status"] == "unknown"
    assert result["standalone_documents"] is None
    _unverified(result)


def test_standalone_inventory_reads_wal_then_closed_snapshot_without_creating_sidecars(tmp_path):
    registry, rag = _databases(tmp_path, projects=("private-workspace",))
    with closing(sqlite3.connect(rag)) as con:
        assert con.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        con.execute("INSERT INTO rag_documents VALUES ('private-workspace','private-path')")
        con.commit()
        assert standalone_inventory(registry, rag)["standalone_documents"] == 1
        con.execute("INSERT INTO rag_documents VALUES ('other','uncommitted')")
        assert standalone_inventory(registry, rag)["standalone_documents"] == 1
        con.rollback()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert set(before) == {registry.name, rag.name}
    result = standalone_inventory(registry, rag)
    assert result["standalone_documents"] == 1
    assert result["unregistered_documents"] == 0
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
    (tmp_path / (rag.name + "-wal")).touch()
    assert standalone_inventory(registry, rag)["status"] == "unknown"


def test_standalone_cli_does_not_limit_observation_to_a_single_registration(tmp_path, monkeypatch, capsys):
    import sys
    from tools.audit_preprocess_inventory import main

    registry, rag = _databases(tmp_path, documents=(("private-workspace", "private-path"),))
    args = ["audit", str(registry), "--rag-database", str(rag), "--standalone-inventory"]
    monkeypatch.setattr(sys, "argv", args)
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["unregistered_documents"] == 1
    _unverified(result)
    monkeypatch.setattr(sys, "argv", [*args, "--root", "elsewhere"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
