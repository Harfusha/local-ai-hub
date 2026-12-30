import os
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.install_identity import state_directory_lease
from local_ai_hub.state_lifecycle import write_state_version
from tools import state_migrations as migrations


@pytest.fixture
def alternate_parent(tmp_path: Path):
    # Use only a newly created temporary directory on a different volume.
    candidates = [Path("D:/"), Path("C:/")] if os.name == "nt" else [Path("/dev/shm")]
    for candidate in candidates:
        try:
            if not candidate.is_dir() or candidate.stat().st_dev == tmp_path.stat().st_dev:
                continue
            temporary = tempfile.TemporaryDirectory(prefix="lah-cross-volume-test-", dir=candidate)
        except OSError:
            continue
        with temporary as directory:
            yield Path(directory)
        return
    pytest.skip("writable second volume unavailable")


def _read_value(database: Path) -> str:
    with closing(sqlite3.connect(database)) as connection:
        return connection.execute("SELECT value FROM sample").fetchone()[0]


def test_cross_volume_publish_and_restore_preserve_failed_snapshot(tmp_path, alternate_parent):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)
    database = state / "sample.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE sample(value TEXT)")
        connection.execute("INSERT INTO sample VALUES ('before')")
        connection.commit()
    (state / "unchanged.txt").write_bytes(b"untouched")
    (state / "changed.txt").write_bytes(b"before")
    unchanged_identity = (state / "unchanged.txt").stat()

    def apply(staged):
        with closing(sqlite3.connect(staged / "sample.sqlite3")) as connection:
            connection.execute("UPDATE sample SET value = 'after'")
            connection.commit()
        (staged / "changed.txt").write_bytes(b"after")
        (staged / "added.txt").write_bytes(b"new")
        return "applied"

    with state_directory_lease(state) as lease:
        backup, _, result = migrations._apply_staged_state_change(
            state, 6, apply, lease=lease, backup_parent=alternate_parent)
        assert result == "applied"
        assert backup.parent == alternate_parent
        migrations._verify_backup_manifest(backup)
        assert _read_value(database) == "after"
        assert (state / "changed.txt").read_bytes() == b"after"
        assert os.path.samestat(unchanged_identity, (state / "unchanged.txt").stat())
        failed = migrations.restore_state_backup(state, backup, lease=lease)

    assert failed is not None and failed.parent == alternate_parent
    migrations._verify_backup_manifest(failed)
    assert _read_value(failed / "sample.sqlite3") == "after"
    assert (failed / "added.txt").read_bytes() == b"new"
    assert _read_value(database) == "before"
    assert (state / "changed.txt").read_bytes() == b"before"
    assert (state / "unchanged.txt").read_bytes() == b"untouched"
    assert not (state / "added.txt").exists()
    assert not os.path.samefile(state / "unchanged.txt", failed / "unchanged.txt")


def test_cross_volume_requires_active_lease(tmp_path, alternate_parent):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)
    with pytest.raises(ValueError, match="active state lease"):
        migrations._apply_staged_state_change(state, 6, lambda _: None, backup_parent=alternate_parent)
    assert not list(alternate_parent.iterdir())
    assert not list(tmp_path.glob("state.backup-*"))


@pytest.mark.skipif(os.name != "nt", reason="Windows ACLs")
def test_cross_volume_preserves_protected_file_acl(tmp_path, alternate_parent):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)
    protected = state / "protected.txt"
    protected.write_bytes(b"before")
    environment = {**os.environ, "LAH_TEST_ACL_FILE": str(protected)}
    # Windows PowerShell must discover its own modules, not PowerShell 7 modules.
    for key in list(environment):
        if key.casefold() == "psmodulepath":
            del environment[key]

    def powershell(script):
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            env=environment, capture_output=True, text=True, timeout=15,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    powershell("$ErrorActionPreference='Stop'; $p=$env:LAH_TEST_ACL_FILE; "
               "$a=Get-Acl -LiteralPath $p; $a.SetAccessRuleProtection($true,$true); "
               "Set-Acl -LiteralPath $p -AclObject $a")
    acl_command = ("$ErrorActionPreference='Stop'; $a=Get-Acl -LiteralPath $env:LAH_TEST_ACL_FILE; "
                   "$a.AreAccessRulesProtected; "
                   "$a.GetSecurityDescriptorSddlForm([System.Security.AccessControl.AccessControlSections]::Access)")
    original_acl = powershell(acl_command)
    assert original_acl.splitlines()[0] == "True"

    def apply(staged):
        (staged / "protected.txt").write_bytes(b"after")

    with state_directory_lease(state) as lease:
        backup, _, _ = migrations._apply_staged_state_change(
            state, 6, apply, lease=lease, backup_parent=alternate_parent)
        assert protected.read_bytes() == b"after"
        assert powershell(acl_command) == original_acl
        migrations.restore_state_backup(state, backup, lease=lease)
    assert protected.read_bytes() == b"before"
    assert powershell(acl_command) == original_acl
