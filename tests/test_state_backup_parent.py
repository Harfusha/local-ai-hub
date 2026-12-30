from pathlib import Path
from contextlib import nullcontext
from unittest.mock import patch

import pytest

from tools import state_migrations as migrations
from tools import setup


def test_backup_parent_is_explicit_and_default_remains_sibling(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "data.txt").write_text("preserve", encoding="utf-8")
    parent = tmp_path / "alternate"
    parent.mkdir()

    default = migrations._make_backup(state, 6)
    with patch.object(migrations, "_check_disk_space", wraps=migrations._check_disk_space) as space:
        alternate = migrations._make_backup(state, 6, backup_parent=parent)

    assert default.parent == state.parent
    assert alternate.parent == parent
    assert space.call_args.args[0] == parent
    assert (alternate / "data.txt").read_text(encoding="utf-8") == "preserve"
    migrations._verify_backup_manifest(alternate)
    assert (state / "data.txt").read_text(encoding="utf-8") == "preserve"


@pytest.mark.parametrize("kind", ["inside", "same", "missing", "relative", "file"])
def test_backup_parent_rejects_unsafe_paths_without_mutating_state(tmp_path: Path, kind: str):
    state = tmp_path / "state"
    state.mkdir()
    (state / "data.txt").write_bytes(b"preserve")
    file = tmp_path / "file"
    file.write_bytes(b"preserve")
    parent = {"inside": state / "child", "same": state, "missing": tmp_path / "missing",
              "relative": Path("relative-backups"), "file": file}[kind]
    if kind == "inside":
        parent.mkdir()
    with pytest.raises(OSError):
        migrations._make_backup(state, 6, backup_parent=parent)
    assert (state / "data.txt").read_bytes() == b"preserve"
    assert not list(tmp_path.rglob("*.backup-v*"))


@pytest.mark.parametrize("initial,restored_owner,install_matches,allowed", [
    ("legacy_unclaimed", None, True, True),
    (None, None, True, False),
    ("claimed", None, True, False),
    ("legacy_unclaimed", "foreign", True, False),
    ("legacy_unclaimed", None, False, False),
    ("claimed", "expected", True, True),
])
def test_rollback_requires_initial_legacy_evidence_and_matching_install(
    tmp_path: Path, initial, restored_owner, install_matches, allowed,
):
    with (
        patch.object(setup, "state_directory_lease", return_value=nullcontext()),
        patch.object(setup, "read_install_identity", return_value="expected" if install_matches else "foreign"),
        patch.object(setup, "read_state_owner_identity", return_value=restored_owner),
    ):
        def verify():
            setup.verify_previous_service_owner(tmp_path / "install", tmp_path / "state", "expected",
                                                initial_state_owner_status=initial)

        if allowed:
            verify()
        else:
            with pytest.raises(setup.InstallIdentityError):
                verify()


def test_backup_parent_rejects_link_component(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    target = tmp_path / "target"
    (target / "child").mkdir(parents=True)
    link = tmp_path / "link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory links unavailable")
    with pytest.raises((OSError, ValueError)):
        migrations._make_backup(state, 6, backup_parent=link / "child")
    assert not list(target.rglob("*.backup-v*"))


def test_legacy_unclaimed_requires_verified_prior_identity(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "data.txt").write_bytes(b"preserve")
    assert setup.inspect_setup_state_ownership(state, object()) == "legacy_unclaimed"
    with pytest.raises(setup.StateMigrationPreflightError) as error:
        setup.inspect_setup_state_ownership(state, None)
    assert error.value.reason_code == "state_owner_missing_prior_install"
    assert (state / "data.txt").read_bytes() == b"preserve"
