import os
import shutil

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows DACLs")


def _set_acl(module, path, acl, protected):
    c, w = module.c, module.w
    handle = module.kernel.CreateFileW(
        str(path), 0x02000000, 7, None, 3, 0x02200000, None
    )
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        result = module.adv.SetSecurityInfo(
            handle,
            1,
            4 | (0x80000000 if protected else 0x20000000),
            None,
            None,
            acl,
            None,
        )
        if result:
            raise c.WinError(result)
    finally:
        module.kernel.CloseHandle(handle)


def _inherited(module, path):
    acl = module.c.create_string_buffer(8)
    module.checked(module.adv.InitializeAcl(acl, 8, 2))
    _set_acl(module, path, acl, False)


def test_restore_preserves_inherited_and_protected_dacls(tmp_path):
    from tools import windows_state_acl as acl

    original = tmp_path / "original"
    original.mkdir()
    _inherited(acl, original)
    data = original / "data.sqlite3"
    data.write_bytes(b"synthetic")
    _inherited(acl, data)
    nested = original / "nested"
    nested.mkdir()
    descriptor = acl.read(nested)
    present, defaulted, dacl = acl.w.BOOL(), acl.w.BOOL(), acl.P()
    acl.checked(
        acl.adv.GetSecurityDescriptorDacl(
            descriptor, acl.c.byref(present), acl.c.byref(dacl), acl.c.byref(defaulted)
        )
    )
    _set_acl(acl, nested, dacl, True)
    (nested / "private.txt").write_text("synthetic", encoding="utf-8")
    _inherited(acl, nested / "private.txt")

    staging = tmp_path / "staging"
    staging.mkdir()
    descriptor = acl.read(staging)
    acl.checked(
        acl.adv.GetSecurityDescriptorDacl(
            descriptor, acl.c.byref(present), acl.c.byref(dacl), acl.c.byref(defaulted)
        )
    )
    _set_acl(acl, staging, dacl, True)
    shutil.copytree(original, staging / "work")
    published = tmp_path / "published"
    os.replace(staging / "work", published)
    result = acl.restore_tree(original, published)
    assert result["checked"] == 4
    for relative in ("", "data.sqlite3", "nested", "nested/private.txt"):
        assert acl.describe(acl.read(original / relative)) == acl.describe(
            acl.read(published / relative)
        )
    assert (published / "data.sqlite3").read_bytes() == b"synthetic"


def test_scan_budget_fails_closed(tmp_path):
    from tools import windows_state_acl as acl

    original, published = tmp_path / "original", tmp_path / "published"
    original.mkdir()
    published.mkdir()
    (original / "data").write_bytes(b"synthetic")
    (published / "data").write_bytes(b"synthetic")
    with pytest.raises(OSError, match="budget exceeded"):
        acl.restore_tree(original, published, max_entries=1)


def test_acl_failure_restores_original_migration_tree(tmp_path, monkeypatch):
    from tools import windows_state_acl as acl
    from tools.state_migrations import StateMigrationError, run_state_migrations
    from local_ai_hub.state_lifecycle import read_state_version
    from tests.test_state_migration_registry import _state_with_v6_agent_schema

    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    (state / "preserved.txt").write_text("original", encoding="utf-8")

    def fail_verification(*args, **kwargs):
        raise OSError("synthetic ACL failure")

    monkeypatch.setattr(acl, "restore_tree", fail_verification)
    with pytest.raises(StateMigrationError, match="synthetic ACL failure") as failure:
        run_state_migrations(state)
    assert failure.value.original_state_restored
    assert read_state_version(state) == 6
    assert (state / "preserved.txt").read_text(encoding="utf-8") == "original"


def test_verification_diagnostics_keep_acl_contents_private():
    from tools import windows_state_acl as acl

    owner = b"synthetic-owner"
    group = b"synthetic-group"
    ace_a = b"\x00\x00\x04\x00"
    ace_b = b"\x00\x10\x04\x00"
    expected = (False, (owner, group), [ace_a, ace_b])

    ordered = acl._verification_failure(expected, (False, (owner, group), [ace_b, ace_a]), directory=True)
    assert ordered.startswith("State DACL verification failed")
    assert "object=directory" in ordered
    assert "protection_changed=False" in ordered
    assert "owner_changed=False" in ordered
    assert "group_changed=False" in ordered
    assert "ace_sequence_changed=True" in ordered
    assert "same_ace_byte_multiset=True" in ordered

    changed = acl._verification_failure(expected, (True, (b"other-owner", b"other-group"), [ace_a]), directory=False)
    assert "object=file" in changed
    assert "protection_changed=True" in changed
    assert "owner_changed=True" in changed
    assert "group_changed=True" in changed
    assert "ace_sequence_changed=True" in changed
    assert "same_ace_byte_multiset=False" in changed
    assert "expected_ace_count=2, actual_ace_count=1" in changed
    assert "expected_inherited_count=1, actual_inherited_count=0" in changed
    for secret in ("synthetic-owner", "synthetic-group", "other-owner", "other-group", repr(ace_a), repr(ace_b)):
        assert secret not in ordered and secret not in changed
