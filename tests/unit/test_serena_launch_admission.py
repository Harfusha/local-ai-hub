"""Serena process launch requires a current background admission."""
from types import SimpleNamespace
import threading
from unittest.mock import Mock

from local_ai_hub import external_tools


def _client(monkeypatch, root):
    class NoThread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            pass

    monkeypatch.setattr(external_tools, "threading", SimpleNamespace(
        RLock=threading.RLock, Lock=threading.Lock, Thread=NoThread))
    monkeypatch.setattr(external_tools.ExternalCodeIntelligence, "_resolve_command",
                        lambda self, backend: "synthetic-serena")
    client = external_tools.ExternalCodeIntelligence({"code_intelligence": {"enabled": True}})
    monkeypatch.setattr(client, "backend_available", lambda backend: True)
    monkeypatch.setattr(client, "_git_ignored_directory_names", lambda root: set())
    monkeypatch.setattr(external_tools, "_managed_tool_environment", lambda env: {})
    return client


def test_serena_deferred_after_language_scan_preserves_session_and_counters(tmp_path, monkeypatch):
    client = _client(monkeypatch, tmp_path)
    root = str(tmp_path.resolve())
    session = Mock()
    client._serena_sessions[root] = session
    client._session_access["serena"][root] = 123
    client._failures["serena"] = 1
    client.index_failures = 3
    gate = {"open": True}

    def language_args(*args):
        gate["open"] = False
        return ["--language", "python"]

    monkeypatch.setattr(client, "_serena_language_args", language_args)
    popen = Mock(side_effect=AssertionError("unexpected process launch"))
    monkeypatch.setattr(external_tools, "popen_managed", popen)
    result = client.index("serena", root, can_start=lambda: gate["open"])
    assert result["success"] is False
    assert result["error_code"] == "external_index_background_deferred"
    assert result["request_not_sent"] is True
    popen.assert_not_called()
    session.close.assert_not_called()
    assert client._serena_sessions[root] is session
    assert client._session_access["serena"][root] == 123
    assert client._failures["serena"] == 1 and client.index_failures == 3


def test_serena_retry_rechecks_admission_without_claiming_nothing_sent(tmp_path, monkeypatch):
    client = _client(monkeypatch, tmp_path)
    gate = {"open": True}
    monkeypatch.setattr(client, "_serena_language_args", lambda *args: ["--language", "python"])
    popen = Mock(side_effect=OSError("synthetic launch failure"))
    monkeypatch.setattr(external_tools, "popen_managed", popen)

    def recover(*args):
        gate["open"] = False
        return True

    monkeypatch.setattr(client, "_recover_backend", recover)
    result = client.index("serena", str(tmp_path), can_start=lambda: gate["open"])
    assert result["success"] is False
    assert result["error_code"] == "external_index_background_deferred"
    assert result.get("request_not_sent") is not True
    popen.assert_called_once()


def test_preprocessor_keeps_prior_revision_until_launch_is_admitted(tmp_path, monkeypatch):
    from contextlib import closing
    import sqlite3

    import pytest
    from local_ai_hub.preprocess import _RetryablePreprocessingError
    from tests.unit.test_preprocess_external_dispatch_recheck import _worker

    worker, root, database, transitions, progress, _, _, _ = _worker(tmp_path, "none", True)
    client = _client(monkeypatch, tmp_path)
    worker.external_tools = client
    worker._external_revision = lambda _: "updated"
    busy = False

    def language_args(*_args):
        nonlocal busy
        busy = True
        return ["--language", "python"]

    def snapshot():
        with closing(sqlite3.connect(database)) as con:
            return con.execute("SELECT revision_hash,status,retry_count FROM external_index_state").fetchall()

    worker.scheduler.foreground_busy = lambda: busy
    monkeypatch.setattr(client, "_serena_language_args", language_args)
    launched = []

    def launch(*args, **kwargs):
        launched.append(snapshot())
        return SimpleNamespace(returncode=0, communicate=lambda **kw: ("", ""))

    monkeypatch.setattr(external_tools, "popen_managed", launch)
    with pytest.raises(_RetryablePreprocessingError) as deferred:
        worker._step_external_index({"root": root}, "serena", "modules")
    assert deferred.value.error_code == "external_index_background_deferred"
    assert snapshot() == [("revision", "ready", 0)]
    assert launched == transitions == progress == []
    assert worker._stats == {"external_indexes": 0, "external_index_failures": 0}

    busy = False
    monkeypatch.setattr(client, "_serena_language_args", lambda *_args: [])
    assert worker._step_external_index({"root": root}, "serena", "modules") is True
    assert launched == [[("updated", "running", 0)]]
    assert snapshot() == [("updated", "ready", 1)]
    assert transitions == [((root,), {"phase": "modules"})]
    assert progress == [(root, 1)]
