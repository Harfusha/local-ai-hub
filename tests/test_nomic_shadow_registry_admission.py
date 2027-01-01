import contextlib
import sqlite3
import threading
from unittest.mock import Mock, patch

import pytest

from local_ai_hub import nomic_candidate_execution, nomic_shadow_finalizer
from tests import test_nomic_shadow_api as api


@pytest.mark.parametrize("when", ["after_read", "inventory", "route"])
def test_shadow_rejects_replaced_registration(tmp_path, monkeypatch, when):
    fixture = api.ShadowServiceTests()
    service = fixture._service({"status": "verified", "count": 0, "receipts": []})
    db = tmp_path / "preprocess.sqlite3"
    with contextlib.closing(sqlite3.connect(db)) as con, con:
        con.execute("CREATE TABLE projects(root TEXT, workspace TEXT, registered_at REAL)")
        con.execute("INSERT INTO projects VALUES(?,?,?)", ("C:/project", api.WORKSPACE, 123.0))

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    def replace():
        with contextlib.closing(connect()) as con, con:
            con.execute("UPDATE projects SET registered_at=124.0")

    service.preprocessor._connect = connect
    if when == "after_read":
        real_match = nomic_shadow_finalizer.retained_files_match

        def match(*args, **kwargs):
            result = real_match(*args, **kwargs)
            replace()
            return result

        monkeypatch.setattr(nomic_shadow_finalizer, "retained_files_match", match)
    elif when == "inventory":
        real_inventory = service.rag.list_original_document_source_receipts

        def inventory(*args, **kwargs):
            result = real_inventory(*args, **kwargs)
            replace()
            return result

        monkeypatch.setattr(service.rag, "list_original_document_source_receipts", inventory)
    else:
        def route(owner, callback, *, wait_timeout, require_current_owner):
            replace()
            return callback(threading.Event())

        service._run_embedding_route = route

    with patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate") as run:
        result = fixture._call(service)
    run.assert_not_called()
    assert result["error_code"] == "nomic_shadow_workspace_roster_changed"
    assert result["operation_not_started"] is True
    assert result["request_not_sent"] is True
    assert result["activation_allowed"] is False


@pytest.mark.parametrize("registered_at", [None, "invalid", 0.0, -1.0, float("inf")])
def test_shadow_rejects_invalid_registration(tmp_path, registered_at):
    fixture = api.ShadowServiceTests()
    service = fixture._service({"status": "verified", "count": 0, "receipts": []})
    db = tmp_path / "preprocess.sqlite3"
    with contextlib.closing(sqlite3.connect(db)) as con, con:
        con.execute("CREATE TABLE projects(root TEXT, workspace TEXT, registered_at REAL)")
        con.execute("INSERT INTO projects VALUES(?,?,?)", ("C:/project", api.WORKSPACE, registered_at))

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    service.preprocessor._connect = connect
    service._run_embedding_route = Mock()
    with patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate") as run:
        result = fixture._call(service)
    service._run_embedding_route.assert_not_called()
    run.assert_not_called()
    assert result["success"] is False
    assert result["operation_not_started"] is True
    assert result["request_not_sent"] is True
    assert result["activation_allowed"] is False
