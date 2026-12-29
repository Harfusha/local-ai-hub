import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.install_identity import StateDirectoryLease
from local_ai_hub.state_lifecycle import read_state_version, write_state_version
from tools.recover_state import recover_interrupted_state
from tools.state_migrations import _verify_backup_manifest


def _interrupted(tmp_path):
    state = tmp_path / "state"
    original = tmp_path / ".state.pre-migration-123"
    original.mkdir()
    write_state_version(original, version=6)
    (original / "notes.txt").write_text("preserve", encoding="utf-8")
    with closing(sqlite3.connect(original / "example.sqlite")) as con:
        con.execute("CREATE TABLE items(value TEXT)")
        con.execute("INSERT INTO items VALUES ('retained')")
        con.commit()
    return state, original


@pytest.mark.parametrize("recreated", [False, True])
def test_offline_recovery_preserves_original_and_verified_backup(tmp_path, recreated):
    state, original = _interrupted(tmp_path)
    if recreated:
        state.mkdir()
    preview = recover_interrupted_state(state, original)
    assert preview["status"] == "preview" and not preview["offline_lease_verified"]
    assert state.exists() == recreated
    result = recover_interrupted_state(state, original, apply=True)
    assert result["status"] == "restored" and read_state_version(state) == 6
    assert (state / "notes.txt").read_text(encoding="utf-8") == "preserve"
    assert (original / "notes.txt").read_text(encoding="utf-8") == "preserve"
    assert _verify_backup_manifest(Path(result["verified_backup"]))["source_version"] == 6
    assert Path(result["empty_target_retained"]).is_dir()
    with closing(sqlite3.connect(state / "example.sqlite")) as con:
        assert con.execute("SELECT value FROM items").fetchall() == [("retained",)]


def test_offline_recovery_retains_quarantined_sqlite_sidecars(tmp_path):
    state, original = _interrupted(tmp_path)
    name = "agent.sqlite.corrupt-123"
    evidence = {name: b"SQLite format 3\0damaged", name + "-wal": b"pending", name + "-shm": b"metadata"}
    for filename, data in evidence.items():
        (original / filename).write_bytes(data)
    result = recover_interrupted_state(state, original, apply=True)
    backup = Path(result["verified_backup"])
    assert set(evidence) <= _verify_backup_manifest(backup)["files"].keys()
    for folder in (state, original, backup):
        for filename, data in evidence.items():
            assert (folder / filename).read_bytes() == data


@pytest.mark.parametrize("condition", ["damaged", "exclusive", "pending_journal"])
def test_cli_refuses_unreadable_sqlite_without_activating(tmp_path, condition):
    state, original = _interrupted(tmp_path)
    database = original / "example.sqlite"
    if condition == "damaged":
        database.write_bytes(b"not a database" * 50)
    before = database.read_bytes()
    with closing(sqlite3.connect(database)) as writer:
        if condition != "damaged":
            writer.execute("BEGIN EXCLUSIVE")
        if condition == "pending_journal":
            writer.execute("INSERT INTO items VALUES ('pending')")
            assert (original / "example.sqlite-journal").stat().st_size > 0
        result = subprocess.run(
            [sys.executable, "-B", "tools/recover_state.py", "--state", str(state),
             "--original-swap", str(original), "--apply"],
            capture_output=True, text=True, timeout=12, check=False,
        )
    assert result.returncode == 1
    assert json.loads(result.stderr)["status"] == "refused"
    assert "example.sqlite" in result.stderr
    assert database.read_bytes() == before
    assert not list(tmp_path.glob("*.backup-v*"))
    assert not (state / "example.sqlite").exists()


def test_cli_restores_committed_wal_after_writer_exits_abruptly(tmp_path):
    state, original = _interrupted(tmp_path)
    database = original / "example.sqlite"
    writer = """
import os, sqlite3, sys
con = sqlite3.connect(sys.argv[1])
assert con.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
con.execute("PRAGMA wal_autocheckpoint=0")
con.execute("INSERT INTO items VALUES ('committed')")
con.commit()
con.execute("INSERT INTO items VALUES ('uncommitted')")
os._exit(73)
"""
    child = subprocess.run([sys.executable, "-B", "-c", writer, str(database)], timeout=10)
    assert child.returncode == 73
    wal = original / "example.sqlite-wal"
    pending = wal.read_bytes()
    assert pending
    result = subprocess.run(
        [sys.executable, "-B", "tools/recover_state.py", "--state", str(state),
         "--original-swap", str(original), "--apply"],
        capture_output=True, text=True, timeout=12, check=True,
    )
    report = json.loads(result.stdout)
    assert report["status"] == "restored"
    assert wal.read_bytes() == pending
    backup = Path(report["verified_backup"])
    _verify_backup_manifest(backup)
    for folder in (state, backup):
        assert not (folder / wal.name).exists()
        with closing(sqlite3.connect((folder / database.name).as_uri() + "?immutable=1", uri=True)) as con:
            assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert con.execute("SELECT value FROM items ORDER BY rowid").fetchall() == [
                ("retained",), ("committed",),
            ]


def test_recovery_refuses_active_or_populated_state(tmp_path):
    state, original = _interrupted(tmp_path)
    with StateDirectoryLease(original, timeout=0):
        with pytest.raises(TimeoutError):
            recover_interrupted_state(state, original, apply=True)
    state.mkdir()
    (state / "current.txt").write_text("current", encoding="utf-8")
    with pytest.raises(ValueError, match="target contains state"):
        recover_interrupted_state(state, original, apply=True)
    assert (state / "current.txt").read_text(encoding="utf-8") == "current"
    assert (original / "notes.txt").exists()


def test_recovery_refuses_target_owned_by_running_runtime(tmp_path):
    state, original = _interrupted(tmp_path)
    with StateDirectoryLease(state, timeout=0):
        with pytest.raises(TimeoutError):
            recover_interrupted_state(state, original, apply=True)
    assert (original / "notes.txt").exists()
    assert not list(tmp_path.glob("*.backup-v*"))


def test_recovers_real_process_exit_between_activation_renames(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)
    (state / "notes.txt").write_text("original", encoding="utf-8")
    script = """
import os, sys
from pathlib import Path
from tools import state_migrations as migrations
state = Path(sys.argv[1])
replace = os.replace
def interrupt(source, destination):
    replace(source, destination)
    if Path(source) == state and '.pre-migration-' in Path(destination).name:
        os._exit(73)
migrations.os.replace = interrupt
migrations._apply_staged_state_change(state, 6, lambda stage: (stage / 'candidate.txt').write_text('new'))
"""
    child = subprocess.run([sys.executable, "-B", "-c", script, str(state)], check=False)
    assert child.returncode == 73 and not state.exists()
    original, = tmp_path.glob(".state.pre-migration-*")
    result = recover_interrupted_state(state, original, apply=True)
    assert result["status"] == "restored"
    assert (state / "notes.txt").read_text(encoding="utf-8") == "original"
    assert not (state / "candidate.txt").exists()
    assert list(tmp_path.glob(".state.migration-*"))


def test_recovery_cli_defaults_to_preview_and_rejects_wrong_swap(tmp_path):
    state, original = _interrupted(tmp_path)
    script = Path(__file__).resolve().parents[1] / "tools" / "recover_state.py"
    result = subprocess.run([sys.executable, "-B", str(script), "--state", str(state),
                             "--original-swap", str(original)], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["status"] == "preview" and not state.exists()
    with pytest.raises(ValueError, match="sibling pre-migration"):
        recover_interrupted_state(tmp_path / "other", original, apply=True)
