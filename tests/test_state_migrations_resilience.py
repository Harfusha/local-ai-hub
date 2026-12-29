import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import pytest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

from tools.state_migrations import (
    discard_stale_migration_artifacts,
    restore_state_backup,
    run_state_migrations,
    inspect_state_migration_path,
    _make_backup,
    _is_process_alive,
    StateMigrationError,
)
from tools.setup import migrate_release_state
from local_ai_hub.state_lifecycle import write_state_version, read_state_version
from tests.test_state_migration_registry import _state_with_v6_agent_schema


@pytest.mark.parametrize("recreated_root", [False, True])
@pytest.mark.parametrize("swap_kind", ["pre-migration", "failed-update"])
def test_offline_migration_refuses_interrupted_activation(tmp_path, recreated_root, swap_kind):
    state = tmp_path / "state"
    swap = tmp_path / f".state.{swap_kind}-123"
    swap.mkdir()
    write_state_version(swap, version=6)
    (swap / "original.txt").write_text("preserve", encoding="utf-8")
    if recreated_root:
        state.mkdir()
    for operation in (inspect_state_migration_path, run_state_migrations):
        with pytest.raises(RuntimeError, match="Interrupted state activation"):
            operation(state)
    assert state.exists() == recreated_root
    assert (swap / "original.txt").read_text(encoding="utf-8") == "preserve"
    if recreated_root:
        assert list(state.iterdir()) == []


def _create_verified_backup(parent: Path, state_name: str, version: int, timestamp_ns: int) -> Path:
    backup = parent / f"{state_name}.backup-v{version}-{timestamp_ns}"
    backup.mkdir(parents=True, exist_ok=True)
    write_state_version(backup, version=version)
    ver_file = backup / "state_version.json"
    ver_hash = hashlib.sha256(ver_file.read_bytes()).hexdigest()
    manifest = {
        "format": 1,
        "kind": "state_migration_backup",
        "source_version": version,
        "timestamp_ns": timestamp_ns,
        "files": {
            "state_version.json": {"sha256": ver_hash, "size_bytes": ver_file.stat().st_size}
        }
    }
    (backup / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return backup


def test_spoofed_prefix_dir_is_not_deleted(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)

    # Spoofed directory matching backup name prefix but without valid manifest
    spoofed = tmp_path / "state.backup-v6-1795512446287817100"
    spoofed.mkdir()
    (spoofed / "user_data.txt").write_text("critical data", encoding="utf-8")

    removed = discard_stale_migration_artifacts(state)

    assert removed == []
    assert spoofed.is_dir()
    assert (spoofed / "user_data.txt").read_text(encoding="utf-8") == "critical data"


def test_partial_or_corrupt_manifest_is_not_deleted(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)

    # Backup with invalid manifest JSON
    corrupt1 = tmp_path / "state.backup-v6-1795512446287817100"
    corrupt1.mkdir()
    (corrupt1 / "manifest.json").write_text("{bad json", encoding="utf-8")

    # Backup with wrong manifest kind
    corrupt2 = tmp_path / "state.backup-v6-1795512446287817200"
    corrupt2.mkdir()
    (corrupt2 / "manifest.json").write_text('{"format": 1, "kind": "unknown"}', encoding="utf-8")

    # Backup where file size doesn't match manifest
    corrupt3 = tmp_path / "state.backup-v6-1795512446287817300"
    corrupt3.mkdir()
    (corrupt3 / "state_version.json").write_text('{"version": 6}', encoding="utf-8")
    (corrupt3 / "manifest.json").write_text(json.dumps({
        "format": 1,
        "kind": "state_migration_backup",
        "source_version": 6,
        "timestamp_ns": 1795512446287817300,
        "files": {"state_version.json": {"sha256": "fake", "size_bytes": 99999}}
    }), encoding="utf-8")

    removed = discard_stale_migration_artifacts(state)

    assert removed == []
    assert corrupt1.is_dir()
    assert corrupt2.is_dir()
    assert corrupt3.is_dir()


def test_active_staging_directory_with_running_pid_is_not_deleted(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)

    stage = tmp_path / ".state.migration-active"
    stage.mkdir()
    # Use current process PID which is guaranteed alive
    (stage / ".migration_lock.json").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    (stage / "data.tmp").write_text("in progress", encoding="utf-8")

    removed = discard_stale_migration_artifacts(state)

    assert removed == []
    assert stage.is_dir()


def test_stale_staging_directory_with_dead_pid_is_deleted(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)

    stage = tmp_path / ".state.migration-stale"
    stage.mkdir()
    (stage / ".migration_lock.json").write_text(json.dumps({"pid": 99999999}), encoding="utf-8")
    (stage / "data.tmp").write_text("abandoned", encoding="utf-8")

    removed = discard_stale_migration_artifacts(state)

    assert removed == [str(stage)]
    assert not stage.exists()


def test_retention_policy_never_deletes_single_recovery_snapshot(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)

    # Only one verified backup exists
    single_backup = _create_verified_backup(tmp_path, "state", 6, 1795512446287817100)

    removed = discard_stale_migration_artifacts(state, retention_count=1)

    assert removed == []
    assert single_backup.is_dir()


def test_retention_policy_prunes_older_verified_backups_exceeding_retention(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)

    b1 = _create_verified_backup(tmp_path, "state", 6, 1000)
    b2 = _create_verified_backup(tmp_path, "state", 6, 2000)
    b3 = _create_verified_backup(tmp_path, "state", 6, 3000)

    # retention_count=1 -> keep newest (b3), prune b1 and b2
    removed = discard_stale_migration_artifacts(state, retention_count=1)

    assert set(removed) == {str(b1), str(b2)}
    assert not b1.exists()
    assert not b2.exists()
    assert b3.is_dir()


def test_restore_state_backup_refuses_corrupted_manifest_file(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)

    backup = _create_verified_backup(tmp_path, "state", 6, 1000)
    # Corrupt a file in the backup
    (backup / "state_version.json").write_text('{"corrupted": true}', encoding="utf-8")

    with pytest.raises(OSError, match="verification failed"):
        restore_state_backup(state, backup)


@pytest.mark.parametrize("phase", ["original", "candidate"])
@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt])
@pytest.mark.parametrize("leased", [False, True])
def test_restore_recovers_original_when_rename_completes_then_raises(tmp_path, monkeypatch, phase, failure, leased):
    from contextlib import nullcontext
    from local_ai_hub.install_identity import state_directory_lease
    from tools import state_migrations

    state = tmp_path / "state"
    state.mkdir()
    (state / "operator.txt").write_text("original", encoding="utf-8")
    backup = _create_verified_backup(tmp_path, "state", 6, 1000)
    replace = state_migrations.os.replace
    triggered = False

    def interrupt_after_replace(source, target):
        nonlocal triggered
        result = replace(source, target)
        source, target = Path(source), Path(target)
        matches = ((phase == "original" and source == state and target.name.startswith(".state.failed-update-"))
                   or (phase == "candidate" and target == state and source.parent.name.startswith(".state.restore-")))
        if matches and not triggered:
            triggered = True
            raise failure("injected interruption")
        return result

    monkeypatch.setattr(state_migrations.os, "replace", interrupt_after_replace)
    with (state_directory_lease(state) if leased else nullcontext(None)) as lease:
        with pytest.raises(failure):
            restore_state_backup(state, backup, lease=lease)
        if lease is not None:
            lease.require_active(state)
    assert triggered
    assert (state / "operator.txt").read_text(encoding="utf-8") == "original"
    assert (backup / "manifest.json").is_file()
    assert not list(tmp_path.glob(".state.failed-update-*"))


@pytest.mark.parametrize("corruption", ["same_size", "missing_manifest", "extra_file", "bad_digest"])
def test_restore_checks_complete_backup_before_touching_active_state(tmp_path: Path, corruption: str):
    state = tmp_path / "state"
    state.mkdir()
    marker = state / "operator-state.txt"
    marker.write_text("preserve active data", encoding="utf-8")
    backup = _create_verified_backup(tmp_path, "state", 6, 1000)
    manifest_path = backup / "manifest.json"
    if corruption == "same_size":
        version_path = backup / "state_version.json"
        original = version_path.read_bytes()
        modified = original.replace(b'"version":6', b'"version":7')
        assert len(modified) == len(original) and modified != original
        version_path.write_bytes(modified)
    elif corruption == "missing_manifest":
        manifest_path.unlink()
    elif corruption == "extra_file":
        (backup / "unexpected.txt").write_text("unverified", encoding="utf-8")
    else:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["files"]["state_version.json"]["sha256"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(OSError, match="verification failed"):
        restore_state_backup(state, backup)

    assert marker.read_text(encoding="utf-8") == "preserve active data"
    assert not list(tmp_path.glob(".state.failed-update-*"))


def test_corrupted_new_backup_never_replaces_last_good_recovery_snapshot(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    older = _create_verified_backup(tmp_path, "state", 6, 1000)
    latest = _create_verified_backup(tmp_path, "state", 6, 2000)
    version_path = latest / "state_version.json"
    version_path.write_bytes(version_path.read_bytes().replace(b'"version":6', b'"version":7'))

    assert discard_stale_migration_artifacts(state, retention_count=1) == []
    assert older.is_dir() and latest.is_dir()


@pytest.mark.parametrize("lock", [None, "{invalid", '{"pid":true}', '{"pid":-1}'])
def test_staging_cleanup_preserves_unknown_ownership(tmp_path: Path, lock: str | None):
    state = tmp_path / "state"
    state.mkdir()
    stage = tmp_path / ".state.migration-operator"
    stage.mkdir()
    if lock is not None:
        (stage / ".migration_lock.json").write_text(lock, encoding="utf-8")
    os.utime(stage, (1, 1))

    assert discard_stale_migration_artifacts(state) == []
    assert stage.is_dir()


def test_staging_cleanup_preserves_process_with_unknown_liveness(monkeypatch):
    def denied(pid: int, signal: int) -> None:
        raise PermissionError("process status unavailable")

    monkeypatch.setattr("tools.state_migrations.sys.platform", "linux")
    monkeypatch.setattr("tools.state_migrations.os.kill", denied)
    assert _is_process_alive(1234) is True


def test_disk_space_preflight_blocks_backup_if_insufficient_space(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)

    with patch("tools.state_migrations.shutil.disk_usage", return_value=type("Usage", (), {"free": 100})()):
        with pytest.raises(OSError, match="insufficient disk space"):
            _make_backup(state, 6)


def test_sqlite_wal_checkpoint_and_quickcheck_in_backup(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)
    db_file = state / "test_data.sqlite3"
    con = sqlite3.connect(db_file)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE items (id INT, val TEXT)")
        con.execute("INSERT INTO items VALUES (1, 'alpha'), (2, 'beta')")
        con.commit()

        # Sidecar file should be ignored during backup in favor of SQLite backup API
        wal_file = state / "test_data.sqlite3-wal"
        if not wal_file.exists():
            wal_file.write_bytes(b"dummy uncheckpointed wal bytes")

        backup = _make_backup(state, 6)
        assert backup.is_dir()
        assert (backup / "manifest.json").is_file()

        # Verify backup database is healthy and has all records
        with closing(sqlite3.connect(backup / "test_data.sqlite3")) as backup_con:
            assert backup_con.execute("PRAGMA quick_check").fetchone() == ("ok",)
            rows = backup_con.execute("SELECT id, val FROM items ORDER BY id").fetchall()
            assert rows == [(1, "alpha"), (2, "beta")]
    finally:
        con.close()


def test_corrupt_sqlite_snapshot_is_preserved_byte_for_byte(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)
    corrupt = state / "cache.sqlite.corrupt-test"
    payload = b"SQLite format 3\x00" + b"damaged snapshot bytes"
    corrupt.write_bytes(payload)

    backup = _make_backup(state, 6)

    assert (backup / corrupt.name).read_bytes() == payload


def test_backup_refuses_a_concurrent_source_inventory_change(tmp_path: Path, monkeypatch):
    from tools import state_migrations

    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)
    copy_file = state_migrations.shutil.copy2

    def copy_then_write(source, target, *args, **kwargs):
        result = copy_file(source, target, *args, **kwargs)
        (state / "newer-state.json").write_text('{"preserve":true}', encoding="utf-8")
        return result

    monkeypatch.setattr(state_migrations.shutil, "copy2", copy_then_write)
    with pytest.raises(OSError, match="state changed while creating backup"):
        _make_backup(state, 6)
    assert (state / "newer-state.json").read_text(encoding="utf-8") == '{"preserve":true}'
    assert not list(tmp_path.glob("state.backup-*"))


def test_activation_rechecks_the_moved_original_before_installing(tmp_path: Path, monkeypatch):
    from tools import state_migrations

    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    replace = state_migrations.os.replace

    def replace_then_write(source, target):
        result = replace(source, target)
        if Path(source) == state and Path(target).name.startswith(".state.pre-migration-"):
            (Path(target) / "newer-state.json").write_text('{"preserve":true}', encoding="utf-8")
        return result

    monkeypatch.setattr(state_migrations.os, "replace", replace_then_write)
    with pytest.raises(StateMigrationError, match="state changed during activation") as failure:
        run_state_migrations(state)
    assert read_state_version(state) == 6
    assert (state / "newer-state.json").read_text(encoding="utf-8") == '{"preserve":true}'
    assert failure.value.backup_path.is_dir()


def test_backup_never_overwrites_an_existing_root_manifest(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    manifest = state / "manifest.json"
    manifest.write_text('{"user_data":true}', encoding="utf-8")
    with pytest.raises(OSError, match="reserved backup manifest"):
        _make_backup(state, 6)
    assert manifest.read_text(encoding="utf-8") == '{"user_data":true}'
    assert not list(tmp_path.glob("state.backup-*"))


@pytest.mark.parametrize("legacy_filename", [False, True])
def test_migrate_release_state_creates_backup_on_existing_state(tmp_path: Path, legacy_filename: bool):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state, old_embeddings=True)
    original_filename = "agent_state.sqlite3" if legacy_filename else "agent_state.sqlite"
    if legacy_filename:
        (state / "agent_state.sqlite").rename(state / original_filename)

    result = migrate_release_state(state, config={})

    assert result["status"] == "migrated"
    assert len(result["backups"]) == 1
    backup_path = Path(result["backups"][0])
    assert backup_path.is_dir()
    assert (backup_path / "manifest.json").is_file()
    with closing(sqlite3.connect(backup_path / original_filename)) as con:
        assert con.execute("SELECT record_id,embedding FROM agent_memory_embeddings").fetchall() == [
            ("memory-1", "[0.1,0.2]"),
        ]
    if legacy_filename:
        from tools.state_migrations import _verified_filename_migration

        archive = state / "archives" / "agent-state-filename-v1" / original_filename
        assert _verified_filename_migration(state / "agent_state.sqlite", archive)
        with closing(sqlite3.connect(archive)) as con:
            assert con.execute("SELECT record_id,embedding FROM agent_memory_embeddings").fetchall() == [
                ("memory-1", "[0.1,0.2]"),
            ]
    restored = tmp_path / "restored"
    assert restore_state_backup(restored, backup_path) is None
    assert read_state_version(restored) == 6


def test_migrate_release_state_always_backs_up_existing_state(tmp_path: Path):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)

    result = migrate_release_state(state, config={})

    assert result["status"] == "migrated"
    assert len(result["backups"]) == 1
    assert Path(result["backups"][0]).is_dir()


def test_independent_legacy_states_can_migrate_restore_and_reopen(tmp_path: Path):
    states = [tmp_path / "hub-a", tmp_path / "hub-b"]
    for state, name in zip(states, ("node-a", "node-b")):
        _state_with_v6_agent_schema(state, old_embeddings=True)
        with closing(sqlite3.connect(state / "agent_state.sqlite")) as connection:
            connection.execute("UPDATE agent_entity_relations SET source_entity=?", (name,))
            connection.commit()

    results = [migrate_release_state(state, config={}, migrate_project_state=False) for state in states]
    assert all(result["status"] == "migrated" for result in results)
    assert all(len(result["backups"]) == 1 for result in results)
    current_version = read_state_version(states[0])
    assert current_version is not None and current_version > 6
    assert read_state_version(states[1]) == current_version

    failed = restore_state_backup(states[1], Path(results[1]["backups"][0]))
    assert failed is not None and failed.is_dir()
    assert read_state_version(states[1]) == 6
    assert read_state_version(states[0]) == current_version
    script = (
        "import json, sqlite3, sys; from contextlib import closing; from pathlib import Path; "
        "root=Path(sys.argv[1]); "
        "connection=sqlite3.connect(root / 'agent_state.sqlite'); "
        "assert connection.execute('PRAGMA integrity_check').fetchone()==('ok',); "
        "source=connection.execute('SELECT source_entity FROM agent_entity_relations').fetchone()[0]; "
        "connection.close(); "
        "print(json.dumps([json.loads((root/'state_version.json').read_text())['version'],source]))"
    )
    def reopen(state: Path):
        result = subprocess.run([sys.executable, "-B", "-c", script, str(state)],
                                check=True, capture_output=True, text=True, timeout=30)
        return json.loads(result.stdout)

    assert reopen(states[0]) == [current_version, "node-a"]
    assert reopen(states[1]) == [6, "node-b"]
    retried = migrate_release_state(states[1], config={}, migrate_project_state=False)
    assert retried["status"] == "migrated"
    assert reopen(states[0]) == [current_version, "node-a"]
    assert reopen(states[1]) == [current_version, "node-b"]



def test_read_only_current_state_accepts_opaque_models_but_backup_preflight_refuses(tmp_path):
    from tools import state_migrations as migrations
    from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION

    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=CURRENT_STATE_VERSION)
    outside = tmp_path / "external"
    models = outside / "models"
    experiment = outside / "candidate"
    models.mkdir(parents=True)
    experiment.mkdir()
    (experiment / "weights.bin").write_bytes(b"synthetic-not-a-model")
    root = state / "experiments" / "embedding-retrieval"
    root.mkdir(parents=True)
    try:
        (state / "models").symlink_to(models, target_is_directory=True)
        (root / "candidate").symlink_to(experiment, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory link fixture unavailable")
    before = (state / "state_version.json").read_bytes()
    plan = migrations.inspect_state_migration_path(state, migrations=())
    assert plan == {"status": "current", "version": CURRENT_STATE_VERSION,
                    "backups": [], "opaque_external_model_links": True}
    with pytest.raises(migrations.StateMigrationPreflightError) as error:
        migrations.require_state_backup_compatible_plan(
            state, plan, state_owner_status="legacy_unclaimed")
    assert error.value.reason_code == "state_backup_opaque_links_unsupported"
    assert error.value.state_owner_status == "legacy_unclaimed"
    assert (state / "state_version.json").read_bytes() == before
    assert (state / "models").is_symlink() and (root / "candidate").is_symlink()
    assert (experiment / "weights.bin").read_bytes() == b"synthetic-not-a-model"
    assert not list(tmp_path.glob("state.backup-v*"))
    # The existing backup path is still strictly fail-closed.
    with pytest.raises(ValueError, match="symlink or junction"):
        migrations._reject_links(state)
    assert not list(tmp_path.glob("state.backup-v*"))


def test_backup_preflight_ordinary_current_and_reserved_manifest(tmp_path):
    from tools import state_migrations as migrations
    from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION

    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=CURRENT_STATE_VERSION)
    plan = migrations.inspect_state_migration_path(state, migrations=())
    assert plan == {"status":"current", "version":CURRENT_STATE_VERSION, "backups":[]}
    migrations.require_state_backup_compatible_plan(state, plan)
    reserved = state / "manifest.json"
    reserved.write_bytes(b"preserve")
    with pytest.raises(migrations.StateMigrationPreflightError) as error:
        migrations.require_state_backup_compatible_plan(state, plan)
    assert error.value.reason_code == "state_backup_reserved_manifest_present"
    assert reserved.read_bytes() == b"preserve"
    assert not list(tmp_path.glob("state.backup-v*"))
