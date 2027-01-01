"""Read back only disposable closed Nomic staging artifacts."""
from contextlib import closing
from copy import deepcopy
import hashlib
from pathlib import Path
import sqlite3

import pytest

from tests.test_nomic_project_only_stage import project_only_stage
from tools.nomic_staged_shadow_coverage import verify_recorded_nomic_shadow_coverage


def _arguments(stage):
    config, result, root, store, legacy_before = stage
    binding = result["artifact_binding"]
    summary = {
        "success": True, "status": "candidate_index_prepared_unqualified",
        "candidate_only": True, "production_authorized": False, "qualified": False,
        "activation_allowed": False, "terminal": True, "retryable": False,
        "candidate_identity_sha256": result["identity"]["identity_sha256"],
        "owner_receipt_sha256": binding["terminal_receipt_sha256"],
        "artifact_sha256": binding["artifact_sha256"],
        "source_count": result["standalone_receipt_count"],
    }
    return config, summary, {
        "device": result["identity"]["device"], "stage_name": Path(result["index_path"]).name,
        "workspace_roots": {"project-only": str(root)}, "source_snapshot": {},
    }


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_recorded_project_only_roundtrip_is_read_only(project_only_stage):
    config, summary, kwargs = _arguments(project_only_stage)
    _, result, _, store, legacy_before = project_only_stage
    path = Path(result["index_path"])
    before = _digest(path)
    report = verify_recorded_nomic_shadow_coverage(config, operator_summary=summary, **kwargs)
    assert report["coverage_verified"] is True
    assert report["activation_allowed"] is False
    assert _digest(path) == before == summary["artifact_sha256"]
    assert _digest(store.db_path) == legacy_before
    assert not any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))


def test_recorded_rejects_each_contradictory_summary_field(project_only_stage):
    config, summary, kwargs = _arguments(project_only_stage)
    changes = (
        ("candidate_identity_sha256", "0" * 64), ("owner_receipt_sha256", "0" * 64),
        ("artifact_sha256", "0" * 64), ("candidate_identity_sha256", 123),
        ("source_count", 1), ("source_count", 0.0), ("source_count", False),
        ("success", False), ("candidate_only", False), ("production_authorized", True),
        ("qualified", True), ("activation_allowed", True), ("terminal", False),
        ("retryable", True), ("status", "active"), ("request_id", 1),
        ("request_id", "trace\n"), ("partial", True), ("outcome_unknown", True),
    )
    for field, value in changes:
        with pytest.raises(ValueError):
            verify_recorded_nomic_shadow_coverage(
                config, operator_summary={**summary, field: value}, **kwargs)


def test_recorded_rejects_wrong_stage_path_device_or_changed_source(project_only_stage):
    config, summary, kwargs = _arguments(project_only_stage)
    _, _, root, _, _ = project_only_stage
    other_device = "cuda:0" if kwargs["device"] == "cpu" else "cpu"
    for change in ({"device": other_device}, {"device": "npu"},
                   {"stage_name": "../" + kwargs["stage_name"]},
                   {"stage_name": str(Path(config["server"]["state_dir"]) / kwargs["stage_name"])},
                   {"stage_name": "final-" + "0" * 32 + ".sqlite3"}):
        with pytest.raises(ValueError):
            verify_recorded_nomic_shadow_coverage(config, operator_summary=summary, **{**kwargs, **change})
    (root / "example.py").write_text("changed = True\n", encoding="utf-8")
    with pytest.raises(ValueError):
        verify_recorded_nomic_shadow_coverage(config, operator_summary=summary, **kwargs)


def test_recorded_rejects_ambiguous_evidence_even_with_rehashed_file(project_only_stage):
    config, summary, kwargs = _arguments(project_only_stage)
    path = Path(project_only_stage[1]["index_path"])
    key = "nomic_shadow_final_owner_evidence"
    with closing(sqlite3.connect(path)) as con:
        original, = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()
    # Parsing alone would accept the last cleanup flag, reproducing the
    # original digest even though the persisted evidence is contradictory.
    for replacement in ('{"cleanup_confirmed":false,' + original[1:], " " * 16385 + original):
        with closing(sqlite3.connect(path)) as con:
            con.execute("UPDATE rag_meta SET value=? WHERE key=?", (replacement, key))
            con.commit()
        rebound = {**summary, "artifact_sha256": _digest(path)}
        with pytest.raises(ValueError, match="staged evidence"):
            verify_recorded_nomic_shadow_coverage(config, operator_summary=rebound, **kwargs)


def test_recorded_rejects_missing_owner_packet_even_with_rehashed_file(project_only_stage):
    config, summary, kwargs = _arguments(project_only_stage)
    path = Path(project_only_stage[1]["index_path"])
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("DELETE FROM rag_meta WHERE key=?",
                           ("nomic_shadow_final_owner_evidence",)).rowcount == 1
        con.commit()
    rebound = deepcopy(summary)
    rebound["artifact_sha256"] = _digest(path)
    with pytest.raises(ValueError):
        verify_recorded_nomic_shadow_coverage(config, operator_summary=rebound, **kwargs)
