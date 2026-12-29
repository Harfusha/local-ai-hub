"""Install ownership accepts only physically identical Windows path aliases."""
from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import install_identity as identity


PLAIN = r"C:\Users\FixtureUser\.local-ai-hub"
EXTENDED = r"\\?\C:\Users\FixtureUser\.local-ai-hub"
UNC = r"\\server\share\Local AI Hub"
EXTENDED_UNC = r"\\?\UNC\server\share\Local AI Hub"


class _Directory:
    def __init__(self, value: str, *, device: int = 1, inode: int = 2,
                 mode: int = stat.S_IFDIR, error: OSError | None = None):
        self.value = value
        self.info = SimpleNamespace(st_dev=device, st_ino=inode, st_mode=mode)
        self.error = error

    def __str__(self):
        return self.value

    def __truediv__(self, name):
        return self.value + "\\" + name

    def stat(self):
        if self.error is not None:
            raise self.error
        return self.info


def _manifest(root):
    return {"schema_version": 2, "product": "local-ai-hub", "install_id": "verified-id",
            "install_root": root, "managed_paths": []}


class WindowsInstallIdentityAliasTest(unittest.TestCase):
    def observe(self, caller, marker, *, directories=None, platform="nt", manifest=None,
                blocked=()):
        observed = []
        if directories is None:
            directories = {caller: _Directory(caller), marker: _Directory(marker)}

        def directory(value):
            spelling = str(value)
            observed.append(spelling)
            if spelling in blocked:
                raise identity.InstallIdentityError("reparse/missing root")
            if spelling not in directories:
                raise AssertionError("unapproved directory read")
            return directories[spelling]

        with patch.object(identity, "os", SimpleNamespace(name=platform, path=os.path)), \
             patch.object(identity, "_directory", side_effect=directory), \
             patch.object(identity, "_read_regular_json", return_value=manifest if manifest is not None else _manifest(marker)):
            result = identity.read_install_identity(caller)
        return result, observed

    def test_exact_default_and_empty_managed_paths_unchanged(self):
        actual, reads = self.observe(PLAIN, PLAIN)
        self.assertEqual(actual.install_id, "verified-id")
        self.assertEqual(str(actual.install_root), PLAIN)
        self.assertEqual(reads, [PLAIN])

    def test_standard_alias_preserves_recorded_spelling(self):
        for caller, marker in ((EXTENDED, PLAIN), (PLAIN, EXTENDED), (EXTENDED_UNC, UNC), (UNC, EXTENDED_UNC)):
            with self.subTest(caller=caller, marker=marker):
                actual, reads = self.observe(caller, marker)
                self.assertEqual(actual.install_id, "verified-id")
                self.assertEqual(str(actual.install_root), marker)
                self.assertEqual(reads, [caller, marker, caller])

    def test_no_case_path_or_namespace_widening(self):
        cases = (
            (EXTENDED, PLAIN.lower()),
            (EXTENDED, r"C:\Users\FixtureUser\other-install"),
            (EXTENDED, r".local-ai-hub"),
            (EXTENDED, r"C:\Users\FixtureUser\folder\..\.local-ai-hub"),
            (r"\\?\Volume{12345678-0000-0000-0000-000000000000}\Hub", PLAIN),
            (r"\\?\GLOBALROOT\Device\HarddiskVolume1\Hub", PLAIN),
            (r"\\.\C:\Users\FixtureUser\.local-ai-hub", PLAIN),
            (r"\\?\C:relative", r"C:relative"),
            (r"\\?\UNC\?\C:\Hub", r"\\?\C:\Hub"),
            (r"\\?\UNC\server", r"\\server"),
            (r"\\?\UNC\server\share\..\Hub", r"\\server\share\..\Hub"),
            (EXTENDED_UNC, UNC.lower()),
        )
        for caller, marker in cases:
            with self.subTest(caller=caller, marker=marker):
                # If literal alias checking regresses, the second unapproved
                # directory lookup fails the test rather than following it.
                with self.assertRaises(identity.InstallIdentityError):
                    self.observe(caller, marker, directories={caller: _Directory(caller)})

    def test_non_windows_never_accepts_alias(self):
        with self.assertRaises(identity.InstallIdentityError):
            self.observe(EXTENDED, PLAIN, platform="posix",
                         directories={EXTENDED: _Directory(EXTENDED)})

    def test_alias_must_resolve_to_exact_marker_spelling(self):
        with self.assertRaises(identity.InstallIdentityError):
            self.observe(EXTENDED, PLAIN, directories={
                EXTENDED: _Directory(EXTENDED),
                PLAIN: _Directory(r"C:\Users\FixtureUser\different"),
            })

    def test_alias_requires_positive_same_file_identity(self):
        for candidate in (
            _Directory(PLAIN, device=3),
            _Directory(PLAIN, inode=3),
            _Directory(PLAIN, inode=0),
            _Directory(PLAIN, mode=stat.S_IFREG),
            _Directory(PLAIN, error=PermissionError("fixture")),
        ):
            with self.subTest(candidate=candidate.info):
                with self.assertRaises(identity.InstallIdentityError):
                    self.observe(EXTENDED, PLAIN, directories={
                        EXTENDED: _Directory(EXTENDED), PLAIN: candidate,
                    })

    def test_both_alias_paths_stay_unlinked_and_available(self):
        for blocked in (PLAIN, EXTENDED):
            with self.subTest(blocked=blocked):
                with self.assertRaises(identity.InstallIdentityError):
                    self.observe(EXTENDED, PLAIN, blocked=(blocked,))

    def test_invalid_manifest_is_not_fixed_by_alias(self):
        for fields in ({"schema_version": True}, {"product": "other"},
                       {"install_id": ""}, {"managed_paths": None}, {"install_root": 7}):
            with self.subTest(fields=fields):
                with self.assertRaises(identity.InstallIdentityError):
                    self.observe(EXTENDED, PLAIN, manifest={**_manifest(PLAIN), **fields})

    def test_alias_rechecks_the_original_root(self):
        actual, expected = _Directory(EXTENDED), _Directory(PLAIN)
        # The original root was valid at the first read; a later metadata
        # failure before same-file proof must not be interpreted as absence.
        with patch.object(identity, "os", SimpleNamespace(name="nt", path=os.path)), \
             patch.object(identity, "_directory", side_effect=[
                 actual, expected, identity.InstallIdentityError("reparse/missing root")
             ]), patch.object(identity, "_read_regular_json", return_value=_manifest(PLAIN)):
            with self.assertRaises(identity.InstallIdentityError):
                identity.read_install_identity(EXTENDED)

    def test_existing_claim_uses_recorded_identity(self):
        actual, expected = _Directory(EXTENDED), _Directory(PLAIN)
        owner = identity.InstallIdentity("verified-id", expected)
        lease = SimpleNamespace(require_active=lambda: Path("/synthetic/state"))
        directories = {EXTENDED: actual, PLAIN: expected}
        with patch.object(identity, "os", SimpleNamespace(name="nt", path=os.path)), \
             patch.object(identity, "_directory", side_effect=lambda value: directories[str(value)]), \
             patch.object(identity, "_read_regular_json", return_value=_manifest(PLAIN)), \
             patch.object(identity, "_read_state_owner", return_value=owner), \
             patch.object(identity, "runtime_install_root", return_value=actual):
            self.assertEqual(identity.validate_runtime_identity(lease), owner)
        # Legacy/unclaimed startup remains neither adopted nor identified.
        with patch.object(identity, "_read_state_owner", return_value=None), \
             patch.object(identity, "runtime_install_root", side_effect=AssertionError("unexpected identity lookup")):
            self.assertIsNone(identity.validate_runtime_identity(lease))

    @unittest.skipUnless(os.name == "nt", "physical Windows drive alias acceptance")
    def test_native_windows_standard_drive_alias(self):
        # Actual regular file with exact plain installer spelling. Do not
        # require or access an SMB server: UNC is covered by the pure controls.
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(strict=True)
            plain = str(root)
            if not (len(plain) >= 3 and plain[1:3] == ":\\"):
                self.skipTest("fixture is not a plain drive")
            (root / identity.INSTALL_MANIFEST_NAME).write_text(
                json.dumps(_manifest(plain)), encoding="utf-8"
            )
            extended = Path("\\\\?\\" + plain)
            direct = identity.read_install_identity(root)
            alias = identity.read_install_identity(extended)
            self.assertEqual(direct, alias)
            self.assertEqual(str(alias.install_root), plain)


if __name__ == "__main__":
    unittest.main()
