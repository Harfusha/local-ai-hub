from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "install_ownership_under_test",
    Path(__file__).resolve().parents[2] / "tools" / "install_ownership.py",
)
if _spec is None or _spec.loader is None:
    raise ImportError("could not load install_ownership.py")
install_ownership = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install_ownership)
_setup_spec = importlib.util.spec_from_file_location(
    "setup_adoption_under_test", Path(__file__).resolve().parents[2] / "tools" / "setup.py"
)
if _setup_spec is None or _setup_spec.loader is None:
    raise ImportError("could not load setup.py")
setup = importlib.util.module_from_spec(_setup_spec)
_setup_spec.loader.exec_module(setup)


class ManagedPathValidationTests(unittest.TestCase):
    def test_rejects_windows_drive_stream_and_ambiguous_paths(self) -> None:
        for path in ("C:outside", "C:/outside", "file:stream", ".", ".. /outside", "folder./file"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                install_ownership._relative_paths([path])

    def test_accepts_relative_paths(self) -> None:
        self.assertEqual(install_ownership._relative_paths(["folder/file", "folder/file"]), ["folder/file"])


class ExternalBlockAdoptionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "install"
        self.root.mkdir()
        install_ownership.write_install_manifest(self.root, [])
        self.target = Path(self.temp.name) / "profile" / "AGENTS.md"
        self.target.parent.mkdir()
        self.marker = {"begin": "<!-- BEGIN LOCAL AI HUB POLICY -->", "end": "<!-- END LOCAL AI HUB POLICY -->"}
        self.block = f"{self.marker['begin']}\r\nOld policy\r\n{self.marker['end']}"
        self.target.write_bytes(f"User text\r\n{self.block}\r\nMore user text\r\n".encode("utf-8"))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_adopts_exact_block_with_rollback_and_idempotent_record(self) -> None:
        adopted = install_ownership.adopt_external_block(
            self.root, self.target, owner_marker=self.marker,
            expected_block=self.block.replace("\r\n", "\n"), consent=True,
            audit_reason="operator requested profile installation",
        )

        self.assertTrue(adopted)
        install_ownership.assert_external_block_writable(
            self.root, self.target, owner_marker=self.marker,
            current_block=self.block.replace("\r\n", "\n"),
        )
        manifest = json.loads((self.root / install_ownership.MANIFEST_NAME).read_text(encoding="utf-8"))
        record = manifest["external_ownership"][0]
        self.assertFalse(record["created_by_hub"])
        self.assertIsNotNone(record["preimage_digest"])
        self.assertEqual(record["adoption_reason"], "operator requested profile installation")
        rollback = self.root / record["rollback_reference"]
        self.assertEqual(rollback.read_bytes().decode("utf-8"), self.block)
        self.assertEqual(install_ownership.adopt_external_block(
            self.root, self.target, owner_marker=self.marker,
            expected_block=self.block.replace("\r\n", "\n"), consent=True,
            audit_reason="operator requested profile installation",
        ), False)

    def test_rollback_reference_cannot_escape_owned_backup_directory(self) -> None:
        install_ownership.adopt_external_block(
            self.root, self.target, owner_marker=self.marker, expected_block=self.block,
            consent=True, audit_reason="operator requested profile installation",
        )
        manifest_path = self.root / install_ownership.MANIFEST_NAME
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for reference in ("C:/outside.txt", "C:outside.txt", "../outside.txt", ".", "other/file.txt"):
            with self.subTest(reference=reference):
                manifest["external_ownership"][0]["rollback_reference"] = reference
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "rollback reference is unsafe"):
                    install_ownership.read_install_manifest(self.root)

    def test_update_refuses_corrupted_rollback_without_changing_manifest(self) -> None:
        install_ownership.adopt_external_block(
            self.root, self.target, owner_marker=self.marker, expected_block=self.block,
            consent=True, audit_reason="operator requested profile installation",
        )
        manifest_path = self.root / install_ownership.MANIFEST_NAME
        original = manifest_path.read_bytes()
        record = install_ownership.read_install_manifest(self.root)["external_ownership"][0]
        (self.root / record["rollback_reference"]).write_bytes(b"corrupted backup")
        with self.assertRaisesRegex(ValueError, "rollback was changed"):
            install_ownership.record_external_block(
                self.root, self.target, kind="text_block", owner_marker=self.marker,
                preimage=self.block, postimage=self.block.replace("Old policy", "Updated policy"),
            )
        self.assertEqual(manifest_path.read_bytes(), original)

    def test_json_update_preserves_and_checks_adopted_rollback(self) -> None:
        target = self.target.parent / "settings.json"
        target.write_text(json.dumps({"servers": {"hub": {"command": "original"}}}), encoding="utf-8")
        value = {"command": "original"}
        install_ownership.adopt_external_json_key(
            self.root, target, container="servers", key="hub", current_value=value,
            consent=True, audit_reason="operator requested JSON adoption",
        )
        manifest_path = self.root / install_ownership.MANIFEST_NAME
        original_manifest = manifest_path.read_bytes()
        record = install_ownership.read_install_manifest(self.root)["external_ownership"][0]
        rollback = self.root / record["rollback_reference"]
        original_backup = rollback.read_bytes()
        rollback.write_bytes(b'{"command":"changed"}')
        with self.assertRaisesRegex(ValueError, "rollback was changed"):
            install_ownership.record_external_json_key(
                self.root, target, container="servers", key="hub", preimage=value, postimage={"command": "new"},
            )
        self.assertEqual(manifest_path.read_bytes(), original_manifest)
        rollback.write_bytes(original_backup)
        install_ownership.record_external_json_key(
            self.root, target, container="servers", key="hub", preimage=value, postimage={"command": "new"},
        )
        updated = install_ownership.read_install_manifest(self.root)["external_ownership"][0]
        self.assertEqual(updated["adoption_reason"], record["adoption_reason"])
        self.assertEqual(updated["rollback_reference"], record["rollback_reference"])

    def test_requires_consent_and_refuses_changed_adopted_block(self) -> None:
        with self.assertRaisesRegex(ValueError, "consent"):
            install_ownership.adopt_external_block(
                self.root, self.target, owner_marker=self.marker, expected_block=self.block, consent=False,
                audit_reason="operator requested profile installation",
            )

        install_ownership.adopt_external_block(
            self.root, self.target, owner_marker=self.marker, expected_block=self.block, consent=True,
            audit_reason="operator requested profile installation",
        )
        current = self.target.read_bytes().decode("utf-8")
        self.target.write_bytes(current.replace("Old policy", "edited policy").encode("utf-8"))
        with self.assertRaisesRegex(ValueError, "changed"):
            install_ownership.adopt_external_block(
                self.root, self.target, owner_marker=self.marker, expected_block=self.block, consent=True,
                audit_reason="operator requested profile installation",
            )

    def test_setup_adopts_only_when_explicit_switch_is_enabled(self) -> None:
        prior_root = setup._ACTIVE_INSTALL_ROOT
        prior_adoption = setup._ADOPT_UNOWNED_HUB_BLOCKS
        try:
            setup._ACTIVE_INSTALL_ROOT = self.root
            setup._ADOPT_UNOWNED_HUB_BLOCKS = False
            with self.assertRaisesRegex(ValueError, "no ownership record"):
                setup._assert_or_adopt_external_block(self.target, self.marker, self.block)

            setup._ADOPT_UNOWNED_HUB_BLOCKS = True
            setup._assert_or_adopt_external_block(self.target, self.marker, self.block)
            install_ownership.assert_external_block_writable(
                self.root, self.target, owner_marker=self.marker, current_block=self.block,
            )
        finally:
            setup._ACTIVE_INSTALL_ROOT = prior_root
            setup._ADOPT_UNOWNED_HUB_BLOCKS = prior_adoption

    def test_refuses_ambiguous_marker_pairs_without_recording_ownership(self) -> None:
        self.target.write_bytes(f"{self.block}\r\n{self.block}\r\n".encode("utf-8"))

        with self.assertRaisesRegex(ValueError, "exactly one ordered marker pair"):
            install_ownership.adopt_external_block(
                self.root, self.target, owner_marker=self.marker, expected_block=self.block,
                consent=True, audit_reason="operator requested profile installation",
            )

        manifest = json.loads((self.root / install_ownership.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["external_ownership"], [])

    def test_updated_adopted_block_preserves_rollback_and_audit_reason(self) -> None:
        install_ownership.adopt_external_block(
            self.root, self.target, owner_marker=self.marker, expected_block=self.block,
            consent=True, audit_reason="operator requested profile installation",
        )
        before = install_ownership.read_install_manifest(self.root)["external_ownership"][0]
        updated = self.block.replace("Old policy", "Updated policy")
        install_ownership.record_external_block(
            self.root, self.target, kind="text_block", owner_marker=self.marker,
            preimage=self.block, postimage=updated,
        )
        after = install_ownership.read_install_manifest(self.root)["external_ownership"][0]
        self.assertEqual(after["adoption_reason"], before["adoption_reason"])
        self.assertEqual(after["rollback_reference"], before["rollback_reference"])
        self.assertEqual(after["preimage_digest"], before["preimage_digest"])
        self.assertEqual((self.root / after["rollback_reference"]).read_bytes().decode("utf-8"), self.block)

    def test_state_owner_manifest_round_trip_and_refuses_legacy_claim(self) -> None:
        state_dir = self.root.parent / "state"
        state_dir.mkdir()

        marker_path = install_ownership.write_state_owner_manifest(state_dir, self.root)
        owner = install_ownership.read_state_owner_manifest(state_dir)

        self.assertIsNotNone(owner)
        self.assertEqual(owner["install_id"], install_ownership.read_install_manifest(self.root)["install_id"])
        self.assertEqual(owner["install_root"], str(self.root.resolve()))
        self.assertEqual(install_ownership.write_state_owner_manifest(state_dir, self.root), marker_path)

        other_root = self.root.parent / "other-install"
        other_root.mkdir()
        install_ownership.write_install_manifest(other_root, [])
        with self.assertRaisesRegex(ValueError, "different installation"):
            install_ownership.write_state_owner_manifest(state_dir, other_root)
        self.assertEqual(install_ownership.read_state_owner_manifest(state_dir), owner)

        legacy_state = self.root.parent / "legacy-state"
        legacy_state.mkdir()
        (legacy_state / "service.managed").write_text("managed 1\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not empty"):
            install_ownership.write_state_owner_manifest(legacy_state, self.root)
        self.assertFalse((legacy_state / install_ownership.STATE_OWNER_MANIFEST_NAME).exists())


if __name__ == "__main__":
    unittest.main()
