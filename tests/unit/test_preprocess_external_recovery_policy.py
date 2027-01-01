"""Optional-index recovery respects current configuration."""
from contextlib import closing
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.preprocess_indexes import PreprocessIndexesMixin


@pytest.fixture
def recovery(tmp_path):
    path = tmp_path / "recovery.sqlite3"
    with closing(sqlite3.connect(path)) as con:
        con.execute("""CREATE TABLE projects(
            root TEXT PRIMARY KEY,status TEXT,phase TEXT,paused INTEGER,
            retry_after REAL,next_check_at REAL,updated_at REAL)""")
        con.execute("CREATE TABLE external_index_state(root TEXT,backend TEXT,status TEXT)")
        con.execute("INSERT INTO projects VALUES('synthetic','complete','complete',0,12,13,14)")
        con.execute("INSERT INTO external_index_state VALUES('synthetic','serena','unavailable')")
        con.commit()
    prep = object.__new__(PreprocessIndexesMixin)
    prep.config = {}
    prep._db_lock = threading.RLock()
    prep._connect = lambda: sqlite3.connect(path)
    probe = Mock(return_value=True)
    prep.external_tools = SimpleNamespace(backend_available=probe)

    def row():
        with closing(sqlite3.connect(path)) as con:
            return con.execute("SELECT status,phase,paused,retry_after,next_check_at,updated_at "
                               "FROM projects WHERE root='synthetic'").fetchone()

    return prep, probe, row


@pytest.mark.parametrize("config", [
    {"code_intelligence": {"preprocess_serena": False}},
    {"code_intelligence": {"serena_enabled": False}},
    {"code_intelligence": {"enabled": False}},
    {"features": {"code_intelligence": False}},
    {"code_intelligence": {"preprocess_serena": "false"}},
    {"code_intelligence": {"serena_enabled": 1}},
])
def test_disabled_policy_never_probes_or_requeues(recovery, config):
    prep, probe, row = recovery
    prep.config = config
    before = row()
    prep._requeue_available_external_indexes()
    probe.assert_not_called()
    assert row() == before


@pytest.mark.parametrize("flag", ["enabled", "serena_enabled"])
def test_disabled_runtime_never_probes_or_requeues(recovery, flag):
    prep, probe, row = recovery
    setattr(prep.external_tools, flag, False)
    before = row()
    prep._requeue_available_external_indexes()
    probe.assert_not_called()
    assert row() == before


@pytest.mark.parametrize("config", [
    {},
    {"code_intelligence": {"enabled": True, "serena_enabled": True, "preprocess_serena": True},
     "features": {"code_intelligence": True}},
])
def test_enabled_policy_requeues_cached_optional_index(recovery, config):
    prep, probe, row = recovery
    prep.config = config
    prep._requeue_available_external_indexes()
    probe.assert_called_once_with("serena")
    assert row()[:5] == ("waiting", "serena_optional", 0, 0, 0)


def test_policy_disabled_during_probe_does_not_write(recovery):
    prep, probe, row = recovery
    prep.config = {"code_intelligence": {"preprocess_serena": True}}
    before = row()

    def disable(_backend):
        prep.config["code_intelligence"]["preprocess_serena"] = False
        return True

    probe.side_effect = disable
    prep._requeue_available_external_indexes()
    probe.assert_called_once_with("serena")
    assert row() == before
