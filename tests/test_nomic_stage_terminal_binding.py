import contextlib
import json
import sqlite3
from pathlib import Path

import pytest

from local_ai_hub.nomic_shadow_finalizer import bind_verified_nomic_terminal_receipt
from local_ai_hub.nomic_shadow_producer import _IDENTITY_META_KEY
from tests.test_nomic_project_only_stage import project_only_stage  # noqa: F401


_BINDING_KEYS = (
    "nomic_shadow_final_owner_evidence",
    "nomic_shadow_final_terminal_receipt_sha256",
    "nomic_shadow_final_artifact_binding_sha256",
)


def _edit_meta(path, operation):
    with contextlib.closing(sqlite3.connect(path)) as con:
        operation(con)
        con.commit()


def test_terminal_binding_allows_exact_replay_but_rejects_rebinding(project_only_stage):
    _, result, _, _, _ = project_only_stage
    path = Path(result["index_path"])
    terminal, identity = result["owner_terminal_receipt"], result["identity"]
    before = path.read_bytes()
    assert bind_verified_nomic_terminal_receipt(path, terminal, identity) == result["artifact_binding"]
    assert path.read_bytes() == before
    with pytest.raises(ValueError):
        bind_verified_nomic_terminal_receipt(path, {**terminal, "terminal_ns": terminal["terminal_ns"] + 1}, identity)
    assert path.read_bytes() == before


def test_terminal_binding_rejects_partial_evidence(project_only_stage):
    _, result, _, _, _ = project_only_stage
    path = Path(result["index_path"])
    terminal, identity = result["owner_terminal_receipt"], result["identity"]
    _edit_meta(path, lambda con: con.execute("DELETE FROM rag_meta WHERE key=?", (_BINDING_KEYS[1],)))
    partial = path.read_bytes()
    with pytest.raises(ValueError):
        bind_verified_nomic_terminal_receipt(path, terminal, identity)
    assert path.read_bytes() == partial


def test_terminal_binding_rejects_different_stage_owner(project_only_stage):
    _, result, _, _, _ = project_only_stage
    path = Path(result["index_path"])

    def alter_owner(con):
        # Remove existing binding so this specifically tests the first-bind gate.
        con.executemany("DELETE FROM rag_meta WHERE key=?", ((key,) for key in _BINDING_KEYS))
        value, = con.execute("SELECT value FROM rag_meta WHERE key=?", (_IDENTITY_META_KEY,)).fetchone()
        identity = json.loads(value)
        identity["owner_session_id"] = "f" * 32 if identity["owner_session_id"] != "f" * 32 else "a" * 32
        raw = json.dumps(identity, sort_keys=True, separators=(",", ":"))
        con.execute("UPDATE rag_meta SET value=? WHERE key=?", (raw, _IDENTITY_META_KEY))

    _edit_meta(path, alter_owner)
    before = path.read_bytes()
    with pytest.raises(ValueError):
        bind_verified_nomic_terminal_receipt(path, result["owner_terminal_receipt"], result["identity"])
    assert path.read_bytes() == before


def test_terminal_binding_accepts_first_complete_binding(project_only_stage):
    _, result, _, _, _ = project_only_stage
    path = Path(result["index_path"])
    _edit_meta(path, lambda con: con.executemany(
        "DELETE FROM rag_meta WHERE key=?", ((key,) for key in _BINDING_KEYS)))
    binding = bind_verified_nomic_terminal_receipt(path, result["owner_terminal_receipt"], result["identity"])
    assert binding["candidate_only"] is True
    assert binding["activation_allowed"] is False
