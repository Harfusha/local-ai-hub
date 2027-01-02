from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub.generated_assets import publish_generation

_spec = importlib.util.spec_from_file_location(
    "update_transaction_under_test", Path(__file__).resolve().parents[2] / "tools" / "update_transaction.py"
)
if _spec is None or _spec.loader is None:
    raise ImportError("could not load update_transaction.py")
update_transaction = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(update_transaction)


class UpdateTransactionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        # macOS may return /var/folders through the /var -> /private/var alias.
        # Canonicalize this test-owned root; deliberate aliases below still
        # exercise the production rejection of linked caller-supplied paths.
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "requirements.txt").write_text("new requirements\n", encoding="utf-8")
        self.install = self.root / "install"
        self.config = self.root / "input-config.toml"
        self.config.write_text("new config\n", encoding="utf-8")
        for name in ("src", "skills", "tools", "plugins"):
            baseline = f"baseline {name}\n" if name in {"skills", "plugins"} else None
            directory = self.source / name
            directory.mkdir(parents=True)
            (directory / "payload.txt").write_text(baseline or f"new {name}\n", encoding="utf-8")
            old = self.install / name
            old.mkdir(parents=True)
            (old / "payload.txt").write_text(baseline or f"old {name}\n", encoding="utf-8")
        self.install.mkdir(exist_ok=True)
        (self.install / "config.toml").write_text("old config\n", encoding="utf-8")
        (self.install / ".local-ai-hub-skill-ownership.json").write_text("manifest\n", encoding="utf-8")
        (self.install / "state").mkdir()
        (self.install / "state" / "state.db").write_text("state\n", encoding="utf-8")
        (self.install / "models").mkdir()
        (self.install / "models" / "user.gguf").write_text("model\n", encoding="utf-8")
        (self.install / ".venv").mkdir()
        (self.install / ".venv" / "marker").write_text("runtime\n", encoding="utf-8")
        publish_generation(self.install, {}, capability_generation="transaction-test-baseline")

    @staticmethod
    def _installed_payload(name: str) -> str:
        return f"baseline {name}\n" if name in {"skills", "plugins"} else f"old {name}\n"

    def _enable_verified_asset_baseline(self):
        (self.install / "pyproject.toml").write_text('[project]\nversion = "8.2.0"\n', encoding="utf-8")
        files = {
            f"{name}/payload.txt": hashlib.sha256(
                (self.install / name / "payload.txt").read_bytes()
            ).hexdigest()
            for name in ("skills", "plugins")
        }
        legacy = self.root / "legacy_release_assets.json"
        legacy.write_text(json.dumps({
            "schema_version": 1,
            "releases": {"8.2.0": {"files": files}},
        }), encoding="utf-8")
        return patch.object(update_transaction, "_LEGACY_RELEASE_ASSETS", legacy, create=True)

    def _publish_verified_assets(self) -> None:
        (self.source / "skills" / "payload.txt").write_bytes(b"shipped skill release one\n")
        (self.source / "plugins" / "payload.txt").write_bytes(b"shipped plugin release one\n")
        with self._enable_verified_asset_baseline():
            success, detail = update_transaction.replace_install_payload(
                self.source, self.install, self.config, (), incoming_verified=True,
            )
        self.assertTrue(success, detail)

    def test_verified_asset_baseline_is_anchored_in_install_ownership_manifest(self) -> None:
        self._publish_verified_assets()

        sidecar = self.install / ".local-ai-hub-release-assets.json"
        ownership_path = self.install / ".local-ai-hub-install-ownership.json"
        ownership = json.loads(ownership_path.read_text(encoding="utf-8"))

        self.assertEqual(
            ownership["release_assets_sha256"], hashlib.sha256(sidecar.read_bytes()).hexdigest(),
        )
        ownership_module = update_transaction._install_ownership_module()
        ownership_module.write_install_manifest(self.install)
        preserved = ownership_module.read_install_manifest(self.install)
        self.assertEqual(
            preserved["release_assets_sha256"], hashlib.sha256(sidecar.read_bytes()).hexdigest(),
        )

    def test_tampered_asset_baseline_refuses_update_without_changing_installed_payload(self) -> None:
        self._publish_verified_assets()
        sidecar = self.install / ".local-ai-hub-release-assets.json"
        baseline = json.loads(sidecar.read_text(encoding="utf-8"))
        baseline["files"]["skills/payload.txt"] = hashlib.sha256(b"forged shipped file").hexdigest()
        sidecar.write_text(json.dumps(baseline, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        old_skill = (self.install / "skills" / "payload.txt").read_bytes()
        old_plugin = (self.install / "plugins" / "payload.txt").read_bytes()
        old_ownership = (self.install / ".local-ai-hub-install-ownership.json").read_bytes()
        (self.source / "skills" / "payload.txt").write_bytes(b"shipped skill release two\n")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (), incoming_verified=True,
        )

        self.assertFalse(success)
        self.assertIn("anchor", detail)
        self.assertEqual((self.install / "skills" / "payload.txt").read_bytes(), old_skill)
        self.assertEqual((self.install / "plugins" / "payload.txt").read_bytes(), old_plugin)
        self.assertEqual((self.install / ".local-ai-hub-install-ownership.json").read_bytes(), old_ownership)

    def test_tampered_asset_baseline_anchor_refuses_update_without_changing_installed_payload(self) -> None:
        self._publish_verified_assets()
        ownership_path = self.install / ".local-ai-hub-install-ownership.json"
        ownership = json.loads(ownership_path.read_text(encoding="utf-8"))
        ownership["release_assets_sha256"] = "0" * 64
        ownership_path.write_text(json.dumps(ownership, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        old_skill = (self.install / "skills" / "payload.txt").read_bytes()
        old_sidecar = (self.install / ".local-ai-hub-release-assets.json").read_bytes()
        (self.source / "skills" / "payload.txt").write_bytes(b"shipped skill release two\n")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (), incoming_verified=True,
        )

        self.assertFalse(success)
        self.assertIn("anchor", detail)
        self.assertEqual((self.install / "skills" / "payload.txt").read_bytes(), old_skill)
        self.assertEqual((self.install / ".local-ai-hub-release-assets.json").read_bytes(), old_sidecar)

    def test_failed_verified_asset_update_rolls_back_baseline_and_anchor(self) -> None:
        self._publish_verified_assets()
        sidecar = self.install / ".local-ai-hub-release-assets.json"
        ownership = self.install / ".local-ai-hub-install-ownership.json"
        old_sidecar = sidecar.read_bytes()
        old_ownership = ownership.read_bytes()
        old_skill = (self.install / "skills" / "payload.txt").read_bytes()
        (self.source / "skills" / "payload.txt").write_bytes(b"shipped skill release two\n")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (), incoming_verified=True,
            after_swap=lambda: (False, "injected activation failure"),
        )

        self.assertFalse(success)
        self.assertIn("rollback completed", detail)
        self.assertEqual(sidecar.read_bytes(), old_sidecar)
        self.assertEqual(ownership.read_bytes(), old_ownership)
        self.assertEqual((self.install / "skills" / "payload.txt").read_bytes(), old_skill)

    def test_ownership_manifest_publish_failure_restores_verified_payload_bytes(self) -> None:
        self._publish_verified_assets()
        sidecar = self.install / ".local-ai-hub-release-assets.json"
        ownership = self.install / ".local-ai-hub-install-ownership.json"
        old_sidecar = sidecar.read_bytes()
        old_ownership = ownership.read_bytes()
        old_skill = (self.install / "skills" / "payload.txt").read_bytes()
        (self.source / "skills" / "payload.txt").write_bytes(b"shipped skill release two\n")
        real_replace = update_transaction.os.replace

        def fail_ownership_publish(source: str | Path, destination: str | Path) -> None:
            if (Path(source).parent.name == "payload"
                    and Path(source).name == ownership.name
                    and Path(destination) == ownership):
                raise OSError("simulated ownership manifest publish failure")
            real_replace(source, destination)

        with patch.object(update_transaction.os, "replace", side_effect=fail_ownership_publish):
            success, detail = update_transaction.replace_install_payload(
                self.source, self.install, self.config, (), incoming_verified=True,
            )

        self.assertFalse(success)
        self.assertIn("simulated ownership manifest publish failure", detail)
        self.assertIn("rollback completed", detail)
        self.assertEqual((self.install / "skills" / "payload.txt").read_bytes(), old_skill)
        self.assertEqual(sidecar.read_bytes(), old_sidecar)
        self.assertEqual(ownership.read_bytes(), old_ownership)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_verified_upgrade_recognizes_exact_legacy_asset_and_records_new_baseline(self) -> None:
        old = self.install / "skills/payload.txt"
        incoming = self.source / "skills/payload.txt"
        old_plugin = self.install / "plugins/payload.txt"
        incoming_plugin = self.source / "plugins/payload.txt"
        old_plugin.write_bytes(b"shipped plugin\n")
        incoming_plugin.write_bytes(b"new plugin\n")
        custom = self.install / "skills/my-skill.md"
        custom.write_bytes(b"keep this operator skill\n")
        (self.install / "generated/capability-generation.json").unlink()
        (self.install / "pyproject.toml").write_text('[project]\nversion = "8.2.0"\n', encoding="utf-8")
        fixture_baselines = self.root / "legacy_release_assets.json"
        fixture_baselines.write_text(json.dumps({
            "schema_version": 1,
            "releases": {"8.2.0": {
                "files": {
                    "skills/payload.txt": hashlib.sha256(old.read_bytes()).hexdigest(),
                    "plugins/payload.txt": hashlib.sha256(b"shipped plugin\r\n").hexdigest(),
                },
                "lf_files": {"plugins/payload.txt": hashlib.sha256(old_plugin.read_bytes()).hexdigest()},
            }},
        }), encoding="utf-8")
        incoming.write_bytes(b"new shipped skill\n")
        with patch.object(update_transaction, "_LEGACY_RELEASE_ASSETS", fixture_baselines, create=True):
            rejected, detail = update_transaction.replace_install_payload(
                self.source, self.install, self.config, (),
            )
            self.assertFalse(rejected, detail)
            success, detail = update_transaction.replace_install_payload(
                self.source, self.install, self.config, (), incoming_verified=True,
            )
        self.assertTrue(success, detail)
        self.assertEqual(old.read_bytes(), incoming.read_bytes())
        self.assertEqual(old_plugin.read_bytes(), incoming_plugin.read_bytes())
        self.assertEqual(custom.read_bytes(), b"keep this operator skill\n")

        incoming.write_bytes(b"next shipped skill\n")
        marker = self.install / ".local-ai-hub-release-assets.json"
        baseline = marker.read_bytes()
        success, detail = update_transaction.replace_install_payload(
            self.install, self.install, self.config, (), incoming_verified=True,
        )
        self.assertTrue(success, detail)
        self.assertEqual(marker.read_bytes(), baseline)
        rejected, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (), incoming_verified=True,
            after_swap=lambda: (False, "activation failed"),
        )
        self.assertFalse(rejected, detail)
        self.assertEqual(old.read_bytes(), b"new shipped skill\n")
        self.assertEqual(marker.read_bytes(), baseline)
        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (), incoming_verified=True,
        )
        self.assertTrue(success, detail)
        self.assertEqual(old.read_bytes(), incoming.read_bytes())
        old.write_bytes(b"operator edit\n")
        incoming.write_bytes(b"third shipped skill\n")
        rejected, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (), incoming_verified=True,
        )
        self.assertFalse(rejected, detail)
        self.assertIn("unowned skills/payload.txt", detail)
        self.assertEqual(old.read_bytes(), b"operator edit\n")

    def test_stop_failure_and_unknown_result_fail_closed(self) -> None:
        python = self.install / ".venv" / "python.exe"
        service = self.install / "tools" / "service.py"
        python.write_text("fake python", encoding="utf-8")
        service.write_text("fake service", encoding="utf-8")
        called = []

        failed, detail = update_transaction.stop_existing_runtime(
            self.install, python, service,
            lambda *args, **kwargs: (called.append(args), SimpleNamespace(returncode=2))[1],
        )
        unknown, unknown_detail = update_transaction.stop_existing_runtime(
            self.install, python, service, lambda *args, **kwargs: None,
        )

        self.assertFalse(failed)
        self.assertIn("exit=2", detail)
        self.assertFalse(unknown)
        self.assertIn("not confirmed", unknown_detail)
        self.assertEqual(len(called), 1)

    def test_stop_uses_installed_config_and_preserves_other_environment(self) -> None:
        python = self.install / ".venv" / "python.exe"
        service = self.install / "tools" / "service.py"
        python.write_text("fake python", encoding="utf-8")
        service.write_text("fake service", encoding="utf-8")
        captured: dict[str, object] = {}

        def runner(*args: object, **kwargs: object) -> SimpleNamespace:
            captured.update(kwargs)
            return SimpleNamespace(returncode=0)

        with patch.dict("os.environ", {"LOCAL_AI_CONFIG": "foreign-config", "F31_KEEP": "keep-me"}):
            stopped, detail = update_transaction.stop_existing_runtime(self.install, python, service, runner)

        self.assertTrue(stopped, detail)
        self.assertEqual(captured["env"]["LOCAL_AI_CONFIG"], str(self.install / "config.toml"))
        self.assertEqual(captured["env"]["F31_KEEP"], "keep-me")
        self.assertEqual(captured["timeout"], 45)

    def test_old_controller_plain_stop_requires_independent_listener_identity(self) -> None:
        python = self.install / ".venv" / "python.exe"
        service = self.install / "tools" / "service.py"
        python.write_text("fake python", encoding="utf-8")
        service.write_text("fake service", encoding="utf-8")
        captured: dict[str, object] = {}
        identity = {
            "pid": 1400,
            "creation_identity": "2027-01-02T10:00:00Z",
            "creation_identity_type": "windows_creation_time_100ns",
            "executable": "C:\\AI\\Ollama\\ollama.exe",
        }
        snapshot = {
            "scope": "loopback", "listener_state": "present",
            "listener_pid": 1400, "identity": identity,
        }

        def runner(command: list[str], **kwargs: object) -> SimpleNamespace:
            captured["command"] = command
            return SimpleNamespace(returncode=0, stdout="stopped")

        with (
            patch.object(update_transaction, "_installed_ollama_url", return_value="http://127.0.0.1:11434"),
            patch.object(update_transaction, "_ollama_listener_snapshot", side_effect=[snapshot, snapshot]),
        ):
            stopped, detail = update_transaction.stop_existing_runtime(
                self.install, python, service, runner, leave_managed_ollama_running=True,
            )

        self.assertTrue(stopped, detail)
        self.assertIn("independent Ollama preservation verified (same_process)", detail)
        self.assertIn("--leave-managed-ollama-running", captured["command"])

    def test_ollama_replacement_and_unknown_preflight_fail_closed(self) -> None:
        python = self.install / ".venv" / "python.exe"
        service = self.install / "tools" / "service.py"
        python.write_text("fake python", encoding="utf-8")
        service.write_text("fake service", encoding="utf-8")
        before_identity = {
            "pid": 1400,
            "creation_identity": "2027-01-02T10:00:00Z",
            "creation_identity_type": "windows_creation_time_100ns",
            "executable": "C:\\AI\\Ollama\\ollama.exe",
        }
        after_identity = {**before_identity, "pid": 1401, "creation_identity": "changed"}
        before = {
            "scope": "loopback", "listener_state": "present",
            "listener_pid": 1400, "identity": before_identity,
        }
        after = {
            "scope": "loopback", "listener_state": "present",
            "listener_pid": 1401, "identity": after_identity,
        }
        calls: list[object] = []

        with (
            patch.object(update_transaction, "_installed_ollama_url", return_value="http://127.0.0.1:11434"),
            patch.object(update_transaction, "_ollama_listener_snapshot", side_effect=[before, after]),
        ):
            replaced, detail = update_transaction.stop_existing_runtime(
                self.install, python, service,
                lambda *args, **kwargs: (calls.append(args), SimpleNamespace(returncode=0, stdout="stopped"))[1],
                leave_managed_ollama_running=True,
            )
        self.assertFalse(replaced)
        self.assertIn("replacement", detail)
        self.assertEqual(len(calls), 1)

        calls.clear()
        unknown = {"scope": "loopback", "listener_state": "unknown", "listener_pid": None, "identity": None}
        with (
            patch.object(update_transaction, "_installed_ollama_url", return_value="http://127.0.0.1:11434"),
            patch.object(update_transaction, "_ollama_listener_snapshot", return_value=unknown),
        ):
            refused, detail = update_transaction.stop_existing_runtime(
                self.install, python, service,
                lambda *args, **kwargs: (calls.append(args), SimpleNamespace(returncode=0))[1],
                leave_managed_ollama_running=True,
            )
        self.assertFalse(refused)
        self.assertIn("pre-stop listener identity is unknown", detail)
        self.assertEqual(calls, [])

    def test_absent_ollama_and_current_receipt_are_verified_by_parent(self) -> None:
        python = self.install / ".venv" / "python.exe"
        service = self.install / "tools" / "service.py"
        python.write_text("fake python", encoding="utf-8")
        service.write_text("fake service", encoding="utf-8")
        absent = {
            "scope": "loopback", "listener_state": "absent",
            "listener_pid": None, "identity": None,
        }
        with (
            patch.object(update_transaction, "_installed_ollama_url", return_value="http://127.0.0.1:11434"),
            patch.object(update_transaction, "_ollama_listener_snapshot", side_effect=[absent, absent]),
        ):
            stopped, detail = update_transaction.stop_existing_runtime(
                self.install, python, service,
                lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="stopped"),
                leave_managed_ollama_running=True,
            )
        self.assertTrue(stopped, detail)
        self.assertIn("verified (absent)", detail)

        identity = {
            "pid": 1400,
            "creation_identity": "2027-01-02T10:00:00Z",
            "creation_identity_type": "windows_creation_time_100ns",
            "executable": "C:\\AI\\Ollama\\ollama.exe",
        }
        same = {
            "scope": "loopback", "listener_state": "present",
            "listener_pid": 1400, "identity": identity,
        }
        receipt = update_transaction._ollama_preservation_receipt(same, same)
        with (
            patch.object(update_transaction, "_installed_ollama_url", return_value="http://127.0.0.1:11434"),
            patch.object(update_transaction, "_ollama_listener_snapshot", side_effect=[same, same]),
        ):
            stopped, detail = update_transaction.stop_existing_runtime(
                self.install, python, service,
                lambda *args, **kwargs: SimpleNamespace(
                    returncode=0, stdout=json.dumps({"ollama_preservation": receipt}),
                ),
                leave_managed_ollama_running=True,
            )
        self.assertTrue(stopped, detail)

    def test_installed_ollama_route_uses_installed_isolated_python(self) -> None:
        python = self.install / ".venv" / "python.exe"
        route = "http://127.0.0.1:11434"
        with patch.object(
            update_transaction.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(route)),
        ) as run:
            observed = update_transaction._installed_ollama_url(python, self.config, {"PATH": "fixture"})

        self.assertEqual(observed, route)
        command = run.call_args.args[0]
        self.assertEqual(command[:2], [str(python), "-I"])
        self.assertIn("load_config", command[4])
        self.assertEqual(run.call_args.kwargs["env"], {"PATH": "fixture"})

    def test_installed_ollama_route_refuses_unknown_result(self) -> None:
        python = self.install / ".venv" / "python.exe"
        with patch.object(
            update_transaction.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=1, stdout=""),
        ):
            self.assertIsNone(update_transaction._installed_ollama_url(python, self.config, {}))

    def test_listener_snapshot_binds_loopback_socket_to_os_process_identity(self) -> None:
        from local_ai_hub import process_utils

        identity = {
            "pid": 1400,
            "creation_identity": "2027-01-02T10:00:00Z",
            "creation_identity_type": "windows_creation_time_100ns",
            "executable": "C:\\AI\\Ollama\\ollama.exe",
        }
        connection = SimpleNamespace(close=lambda: None)
        with (
            patch.object(update_transaction.socket, "create_connection", return_value=connection),
            patch.object(process_utils, "find_listening_pid", return_value=1400),
            patch.object(process_utils, "process_identity", return_value=identity),
        ):
            snapshot = update_transaction._ollama_listener_snapshot("http://127.0.0.1:11434")

        self.assertEqual(snapshot["listener_state"], "present")
        self.assertEqual(snapshot["listener_pid"], 1400)
        self.assertEqual(snapshot["identity"], identity)

    def test_listener_snapshot_distinguishes_proven_absence_from_probe_failure(self) -> None:
        with patch.object(update_transaction.socket, "create_connection", side_effect=ConnectionRefusedError()):
            absent = update_transaction._ollama_listener_snapshot("http://127.0.0.1:11434")
        self.assertEqual(absent["listener_state"], "absent")

        with patch.object(update_transaction.socket, "create_connection", side_effect=TimeoutError()):
            unknown = update_transaction._ollama_listener_snapshot("http://127.0.0.1:11434")
        self.assertEqual(unknown["listener_state"], "unknown")
        self.assertFalse(update_transaction._ollama_snapshot_proven(unknown))

    def test_verified_ollama_receipt_accepts_same_process_or_absence(self) -> None:
        identity = {
            "pid": 1400,
            "creation_identity": "2027-01-02T10:00:00Z",
            "creation_identity_type": "windows_creation_time_100ns",
            "executable": "C:\\AI\\Ollama\\ollama.exe",
        }
        base = {
            "domain": "local-ai-hub.ollama-preservation.v1",
            "verified": True,
            "ownership": "not_inferred_from_parent_process",
        }
        same = {"scope": "loopback", "listener_state": "present", "listener_pid": 1400, "identity": identity}
        preserved = {**base, "status": "same_process", "before": same, "after": same}
        absent_state = {"scope": "loopback", "listener_state": "absent", "listener_pid": None, "identity": None}
        absent = {**base, "status": "absent", "before": absent_state, "after": absent_state}
        self.assertTrue(update_transaction._valid_ollama_preservation_receipt(preserved))
        self.assertTrue(update_transaction._valid_ollama_preservation_receipt(absent))

    def test_ollama_receipt_rejects_replacement_and_mutated_identity(self) -> None:
        before_identity = {
            "pid": 1400,
            "creation_identity": "2027-01-02T10:00:00Z",
            "creation_identity_type": "windows_creation_time_100ns",
            "executable": "C:\\AI\\Ollama\\ollama.exe",
        }
        after_identity = {**before_identity}
        base = {
            "domain": "local-ai-hub.ollama-preservation.v1",
            "status": "same_process",
            "verified": True,
            "ownership": "not_inferred_from_parent_process",
        }
        before = {"scope": "loopback", "listener_state": "present", "listener_pid": 1400, "identity": before_identity}
        replacement = {"scope": "loopback", "listener_state": "present", "listener_pid": 1401, "identity": {**after_identity, "pid": 1401}}
        mutated = {"scope": "loopback", "listener_state": "present", "listener_pid": 1400, "identity": {**after_identity, "creation_identity": "different"}}
        for receipt in (
            {**base, "before": before, "after": replacement},
            {**base, "before": before, "after": mutated},
            {**base, "before": before, "after": before, "verified": False},
            {**base, "before": before, "after": before, "ownership": "parent_chain_only"},
        ):
            self.assertFalse(update_transaction._valid_ollama_preservation_receipt(receipt))

    def test_stop_requires_regular_installed_config(self) -> None:
        python = self.install / ".venv" / "python.exe"
        service = self.install / "tools" / "service.py"
        python.write_text("fake python", encoding="utf-8")
        service.write_text("fake service", encoding="utf-8")
        (self.install / "config.toml").unlink()
        called = False

        def runner(*args: object, **kwargs: object) -> SimpleNamespace:
            nonlocal called
            called = True
            return SimpleNamespace(returncode=0)

        stopped, detail = update_transaction.stop_existing_runtime(self.install, python, service, runner)

        self.assertFalse(stopped)
        self.assertIn("no regular installed config.toml", detail)
        self.assertFalse(called)

    def test_staging_copy_failure_leaves_existing_payload_untouched(self) -> None:
        original_copytree = update_transaction.shutil.copytree
        stop_called = False

        def fail_on_skills(source: str | Path, destination: str | Path, **kwargs: object) -> Path:
            if Path(source).name == "skills":
                raise OSError("simulated staging copy failure")
            return original_copytree(source, destination, **kwargs)

        def stop_runtime() -> tuple[bool, str]:
            nonlocal stop_called
            stop_called = True
            return True, "stopped"

        with patch.object(update_transaction.shutil, "copytree", side_effect=fail_on_skills):
            success, detail = update_transaction.replace_install_payload(
                self.source, self.install, self.config, ("requirements.txt",), before_commit=stop_runtime,
            )

        self.assertFalse(success)
        self.assertIn("rollback completed", detail)
        self.assertFalse(stop_called)
        for name in ("src", "skills", "tools", "plugins"):
            self.assertEqual((self.install / name / "payload.txt").read_text(encoding="utf-8"), self._installed_payload(name))

    def test_update_preserves_generated_plugin_assets_and_operator_edits(self) -> None:
        relative = "plugins/copilot/local-ai-hub/skills/local-ai-orchestrator/SKILL.md"
        source_skill = self.source / relative
        source_skill.parent.mkdir(parents=True)
        source_skill.write_text("package snapshot\n", encoding="utf-8")
        installed_skill = self.install / relative
        installed_skill.parent.mkdir(parents=True)
        installed_skill.write_text("generated skill\n", encoding="utf-8")
        custom_skill = self.install / "skills" / "operator" / "custom.md"
        custom_skill.parent.mkdir(parents=True)
        custom_skill.write_text("operator-owned custom skill\n", encoding="utf-8")
        publish_generation(self.install, {relative: b"generated skill\n"}, capability_generation="one")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
        )

        self.assertTrue(success, detail)
        self.assertEqual(installed_skill.read_text(encoding="utf-8"), "generated skill\n")
        self.assertEqual(custom_skill.read_text(encoding="utf-8"), "operator-owned custom skill\n")
        publish_generation(self.install, {relative: b"updated skill\n"}, capability_generation="two")

        installed_skill.write_text("operator edit\n", encoding="utf-8")
        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
        )

        self.assertTrue(success, detail)
        self.assertEqual(installed_skill.read_text(encoding="utf-8"), "operator edit\n")
        self.assertEqual(custom_skill.read_text(encoding="utf-8"), "operator-owned custom skill\n")
        with self.assertRaisesRegex(ValueError, "managed generation conflict"):
            publish_generation(self.install, {relative: b"next skill\n"}, capability_generation="three")

    def test_update_refuses_to_replace_setup_owned_codex_http_manifest_with_stdio_template(self) -> None:
        relative = "plugins/codex/local-ai-hub/mcp.json"
        source_manifest = self.source / relative
        source_manifest.parent.mkdir(parents=True)
        stdio_manifest = b'{"mcpServers":{"local-ai":{"type":"stdio","command":"python"}}}\n'
        source_manifest.write_bytes(stdio_manifest)
        installed_manifest = self.install / relative
        installed_manifest.parent.mkdir(parents=True)
        installed_manifest.write_text(
            '{"mcpServers":{"local-ai":{"type":"streamable-http",'
            '"url":"http://127.0.0.1:11436/mcp"}}}\n',
            encoding="utf-8",
        )
        before = installed_manifest.read_bytes()
        (self.install / "pyproject.toml").write_text('[project]\nversion = "8.2.0"\n', encoding="utf-8")
        release_assets = self.root / "legacy_release_assets.json"
        release_assets.write_text(json.dumps({
            "schema_version": 1,
            "releases": {"8.2.0": {"files": {
                relative: hashlib.sha256(stdio_manifest).hexdigest(),
            }}},
        }), encoding="utf-8")

        with patch.object(update_transaction, "_LEGACY_RELEASE_ASSETS", release_assets, create=True):
            for incoming_verified in (False, True):
                with self.subTest(incoming_verified=incoming_verified):
                    success, detail = update_transaction.replace_install_payload(
                        self.source, self.install, self.config, (), incoming_verified=incoming_verified,
                    )
                    self.assertFalse(success)
                    self.assertIn("unowned plugins/codex/local-ai-hub/mcp.json", detail)
                    self.assertIn("differs from incoming payload", detail)
                    self.assertEqual(installed_manifest.read_bytes(), before)

    def test_missing_manifest_preserves_unowned_addition(self) -> None:
        (self.install / "generated" / "capability-generation.json").unlink()
        custom = self.install / "skills" / "operator" / "custom.md"
        custom.parent.mkdir(parents=True)
        custom.write_text("operator-owned\n", encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
        )

        self.assertTrue(success, detail)
        self.assertEqual(custom.read_text(encoding="utf-8"), "operator-owned\n")

    def test_missing_manifest_refuses_overlapping_change_without_old_baseline(self) -> None:
        (self.install / "generated" / "capability-generation.json").unlink()
        (self.source / "skills" / "payload.txt").write_text("different package bytes\n", encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
        )

        self.assertFalse(success)
        self.assertIn("no recorded old-release baseline", detail)
        self.assertEqual((self.install / "skills" / "payload.txt").read_text(encoding="utf-8"), "baseline skills\n")

    def test_missing_manifest_allows_fresh_install_without_existing_payload(self) -> None:
        fresh = self.root / "fresh-install"

        success, detail = update_transaction.replace_install_payload(
            self.source, fresh, self.config, (),
        )

        self.assertTrue(success, detail)
        self.assertEqual((fresh / "skills" / "payload.txt").read_text(encoding="utf-8"), "baseline skills\n")

    def test_manifested_update_preserves_unowned_addition(self) -> None:
        custom = self.install / "plugins" / "operator" / "custom.md"
        custom.parent.mkdir(parents=True)
        custom.write_text("operator-owned\n", encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
        )

        self.assertTrue(success, detail)
        self.assertEqual(custom.read_text(encoding="utf-8"), "operator-owned\n")

    def test_manifested_update_refuses_unowned_overlap_with_different_bytes(self) -> None:
        custom = self.install / "skills" / "operator.md"
        incoming = self.source / "skills" / "operator.md"
        custom.write_text("operator edit\n", encoding="utf-8")
        incoming.write_text("different package bytes\n", encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
        )

        self.assertFalse(success)
        self.assertIn("no recorded old-release baseline", detail)
        self.assertEqual(custom.read_text(encoding="utf-8"), "operator edit\n")

    def test_invalid_manifest_refuses_payload_replacement(self) -> None:
        manifest = self.install / "generated" / "capability-generation.json"
        manifest.write_text("{invalid", encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
        )

        self.assertFalse(success)
        self.assertIn("manifest is unreadable", detail)
        self.assertEqual((self.install / "skills" / "payload.txt").read_text(encoding="utf-8"), "baseline skills\n")

    def test_linked_manifest_refuses_payload_replacement(self) -> None:
        manifest = self.install / "generated" / "capability-generation.json"
        external = self.root / "external-manifest.json"
        external.write_text(manifest.read_text(encoding="utf-8"), encoding="utf-8")
        manifest.unlink()
        try:
            manifest.symlink_to(external)
        except OSError as exc:
            self.skipTest(f"file symlinks unavailable: {exc}")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
        )

        self.assertFalse(success)
        self.assertIn("manifest contains a link", detail)
        self.assertEqual((self.install / "plugins" / "payload.txt").read_text(encoding="utf-8"), "baseline plugins\n")

    def test_manifest_link_detection_fails_closed(self) -> None:
        manifest = self.install / "generated" / "capability-generation.json"
        with patch.object(
            update_transaction, "_has_link_component",
            side_effect=lambda path: Path(path) == manifest,
        ):
            success, detail = update_transaction.replace_install_payload(
                self.source, self.install, self.config, (),
            )

        self.assertFalse(success)
        self.assertIn("manifest contains a link", detail)
        self.assertEqual((self.install / "skills" / "payload.txt").read_text(encoding="utf-8"), "baseline skills\n")

    def test_swap_failure_rolls_back_prior_targets_and_preserves_user_state(self) -> None:
        real_replace = update_transaction.os.replace

        def fail_skills_swap(source: str | Path, destination: str | Path) -> None:
            if Path(source).parent.name == "payload" and Path(source).name == "skills":
                raise OSError("simulated payload swap failure")
            real_replace(source, destination)

        with patch.object(update_transaction.os, "replace", side_effect=fail_skills_swap):
            success, detail = update_transaction.replace_install_payload(
                self.source, self.install, self.config, ("requirements.txt",)
            )

        self.assertFalse(success)
        self.assertIn("rollback completed", detail)
        for name in ("src", "skills", "tools", "plugins"):
            self.assertEqual((self.install / name / "payload.txt").read_text(encoding="utf-8"), self._installed_payload(name))
        self.assertEqual((self.install / "config.toml").read_text(encoding="utf-8"), "old config\n")
        self.assertEqual((self.install / ".local-ai-hub-skill-ownership.json").read_text(encoding="utf-8"), "manifest\n")
        self.assertEqual((self.install / "state" / "state.db").read_text(encoding="utf-8"), "state\n")
        self.assertEqual((self.install / "models" / "user.gguf").read_text(encoding="utf-8"), "model\n")
        self.assertEqual((self.install / ".venv" / "marker").read_text(encoding="utf-8"), "runtime\n")

    def test_swap_rollback_reports_runtime_stays_stopped(self) -> None:
        real_replace = update_transaction.os.replace

        def fail_skills_swap(source: str | Path, destination: str | Path) -> None:
            if Path(source).parent.name == "payload" and Path(source).name == "skills":
                raise OSError("simulated payload swap failure")
            real_replace(source, destination)

        with patch.object(update_transaction.os, "replace", side_effect=fail_skills_swap):
            success, detail = update_transaction.replace_install_payload(
                self.source, self.install, self.config, ("requirements.txt",),
                before_commit=lambda: (True, "stop confirmed"),
            )

        self.assertFalse(success)
        self.assertIn("runtime remains stopped after rollback", detail)
        self.assertIn("service restart skipped", detail)

    def test_rejects_linked_install_and_source_ancestors(self) -> None:
        install_alias = self.root / "install-alias"
        source_alias = self.root / "source-alias"
        try:
            install_alias.symlink_to(self.install, target_is_directory=True)
            source_alias.symlink_to(self.source, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"directory symlinks unavailable: {exc}")

        unsafe_install, install_detail = update_transaction.replace_install_payload(
            self.source, install_alias, self.config, ("requirements.txt",),
        )
        unsafe_source, source_detail = update_transaction.replace_install_payload(
            source_alias, self.install, self.config, ("requirements.txt",),
        )

        self.assertFalse(unsafe_install)
        self.assertIn("link or junction", install_detail)
        self.assertFalse(unsafe_source)
        self.assertIn("link or junction", source_detail)

    def test_stop_failure_blocks_live_swap_and_keeps_old_payload(self) -> None:
        success, detail = update_transaction.replace_install_payload(
            self.source,
            self.install,
            self.config,
            ("requirements.txt",),
            before_commit=lambda: (False, "stop outcome unknown"),
        )

        self.assertFalse(success)
        self.assertIn("before live install swap or service start", detail)
        self.assertIn("stop outcome unknown", detail)
        for name in ("src", "skills", "tools", "plugins"):
            self.assertEqual((self.install / name / "payload.txt").read_text(encoding="utf-8"), self._installed_payload(name))

    def test_successful_swap_preserves_user_runtime_data(self) -> None:
        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, ("requirements.txt",),
        )

        self.assertTrue(success)
        self.assertIn("staged verification passed", detail)
        self.assertEqual((self.install / "src" / "payload.txt").read_text(encoding="utf-8"), "new src\n")
        self.assertEqual((self.install / "config.toml").read_text(encoding="utf-8"), "new config\n")
        self.assertEqual((self.install / ".local-ai-hub-skill-ownership.json").read_text(encoding="utf-8"), "manifest\n")
        self.assertEqual((self.install / "state" / "state.db").read_text(encoding="utf-8"), "state\n")
        self.assertEqual((self.install / "models" / "user.gguf").read_text(encoding="utf-8"), "model\n")
        self.assertEqual((self.install / ".venv" / "marker").read_text(encoding="utf-8"), "runtime\n")

    def test_browser_bridge_payload_is_installed_and_restored_on_failure(self) -> None:
        bridge = self.source / "browser_bridge"
        bridge.mkdir()
        (bridge / "manifest.json").write_text('{"manifest_version":3}\n', encoding="utf-8")
        installed_bridge = self.install / "browser_bridge"
        installed_bridge.mkdir()
        (installed_bridge / "obsolete.js").write_text("old extension", encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
            after_swap=lambda: (False, "activation failed"),
        )
        self.assertFalse(success)
        self.assertIn("rollback completed", detail)
        self.assertEqual((installed_bridge / "obsolete.js").read_text(encoding="utf-8"), "old extension")
        self.assertFalse((installed_bridge / "manifest.json").exists())

        success, detail = update_transaction.replace_install_payload(self.source, self.install, self.config, ())
        self.assertTrue(success, detail)
        self.assertFalse((installed_bridge / "obsolete.js").exists())
        self.assertEqual((installed_bridge / "manifest.json").read_bytes(), (bridge / "manifest.json").read_bytes())

    def test_one_time_retired_dashboard_report_cleanup_is_transactional(self) -> None:
        retired = self.install / "auto-update-dashboard.json"
        retired.write_text("{\"status\":\"complete\"}\n", encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
            retired_files=update_transaction.RETIRED_INSTALL_FILES,
        )

        self.assertTrue(success)
        self.assertIn("one-time dashboard cleanup", detail)
        self.assertFalse(retired.exists())

    def test_update_tree_swap_removes_retired_dashboard_assets(self) -> None:
        retired_asset = self.install / "src" / "local_ai_hub" / "ui_static" / "dashboard.html"
        retired_asset.parent.mkdir(parents=True)
        retired_asset.write_text("retired dashboard", encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
        )

        self.assertTrue(success, detail)
        self.assertFalse(retired_asset.exists())
        self.assertEqual((self.install / "src" / "payload.txt").read_text(encoding="utf-8"), "new src\n")
        self.assertEqual((self.install / "state" / "state.db").read_text(encoding="utf-8"), "state\n")

    def test_failed_activation_restores_retired_dashboard_report(self) -> None:
        retired = self.install / "auto-update-dashboard.json"
        original = "{\"status\":\"pending\"}\n"
        retired.write_text(original, encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
            retired_files=update_transaction.RETIRED_INSTALL_FILES,
            after_swap=lambda: (False, "injected activation failure"),
            after_rollback=lambda: None,
        )

        self.assertFalse(success)
        self.assertIn("rollback completed", detail)
        self.assertEqual(retired.read_text(encoding="utf-8"), original)

    def test_retired_manifest_digest_change_aborts_without_deleting_user_file(self) -> None:
        manifest = self.install / "package.json"
        manifest.write_text('{"name":"local-ai-hub-frontend"}\n', encoding="utf-8")
        expected = update_transaction._file_digest(manifest)

        def edit_manifest() -> tuple[bool, str]:
            manifest.write_text('{"name":"user-project"}\n', encoding="utf-8")
            return True, "runtime stopped"

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (), retired_files=("package.json",),
            retired_file_digests={"package.json": expected}, before_commit=edit_manifest,
        )

        self.assertFalse(success)
        self.assertIn("changed after migration inspection", detail)
        self.assertEqual(manifest.read_text(encoding="utf-8"), '{"name":"user-project"}\n')

    def test_failed_activation_restores_hash_checked_dashboard_manifest(self) -> None:
        manifest = self.install / "package.json"
        original = '{"name":"local-ai-hub-frontend"}\n'
        manifest.write_text(original, encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (), retired_files=("package.json",),
            retired_file_digests={"package.json": update_transaction._file_digest(manifest)},
            after_swap=lambda: (False, "injected activation failure"), after_rollback=lambda: None,
        )

        self.assertFalse(success)
        self.assertIn("rollback completed", detail)
        self.assertEqual(manifest.read_text(encoding="utf-8"), original)

    def test_retired_dashboard_cleanup_rejects_unsafe_names_and_links(self) -> None:
        unsafe, unsafe_detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (), retired_files=("../outside",),
        )
        self.assertFalse(unsafe)
        self.assertIn("unsafe retired install filename", unsafe_detail)

        alias = self.root / "outside-report.json"
        alias.write_text("keep\n", encoding="utf-8")
        retired = self.install / "auto-update-dashboard.json"
        try:
            retired.symlink_to(alias)
        except OSError as exc:
            self.skipTest(f"file symlinks unavailable: {exc}")
        linked, linked_detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
            retired_files=update_transaction.RETIRED_INSTALL_FILES,
        )
        self.assertFalse(linked)
        self.assertIn("retired install target is a link", linked_detail)
        self.assertEqual(alias.read_text(encoding="utf-8"), "keep\n")

    def test_retired_dashboard_cleanup_refuses_non_file_targets(self) -> None:
        retired = self.install / "auto-update-dashboard.json"
        retired.mkdir()
        sentinel = retired / "operator-data.txt"
        sentinel.write_text("preserve\n", encoding="utf-8")

        success, detail = update_transaction.replace_install_payload(
            self.source, self.install, self.config, (),
            retired_files=update_transaction.RETIRED_INSTALL_FILES,
        )

        self.assertFalse(success)
        self.assertIn("not a regular file", detail)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "preserve\n")


if __name__ == "__main__":
    unittest.main()
