"""Inert owner-console and stopped-managed-owner tests, no real publication."""
from pathlib import PurePosixPath
from types import SimpleNamespace
import hashlib
import json
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from local_ai_hub import nomic_cpu_runtime_maintenance as sut
from local_ai_hub import nomic_cpu_runtime_canonical_publication as canonical


class Path(PurePosixPath):
    def is_file(self):
        return True


def _raw(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


class ConsoleTests(unittest.TestCase):
    def _case(self, kind):
        install, state = Path("/fixture/install"), Path("/fixture/state")
        candidate = state / "runtime" / ("nomic-cpu-candidate-" + "c" * 64)
        managed = state / "runtime" / "llama.cpp-nomic-cpu"
        owner = SimpleNamespace(install_id="test-owner", install_root=install)
        stage, review = _raw({"stage": 1}), _raw({"review": 1})
        sha = lambda raw: hashlib.sha256(raw).hexdigest()
        plan = dict(schema=sut._PLAN_SCHEMA, status="publication_plan_pending_separate_authorization",
                    install_id=owner.install_id, install_root=str(install), state_dir=str(state),
                    candidate_dir=str(candidate), managed_runtime_path=str(managed),
                    stage_receipt_sha256=sha(stage), review_receipt_sha256=sha(review),
                    runtime_manifest_sha256="d" * 64, runtime_closure_sha256="e" * 64,
                    archive_sha256=sut._ARCHIVE_SHA, runtime_member_count=51,
                    publication_authorized=False, publication_performed=False, runtime_active=False,
                    activation_allowed=False, qualification_receipt_issued=False)
        if kind == "wrong_scope":
            plan["install_id"] = "other"
        plan_raw = _raw(plan)
        plan_sha = sha(plan_raw)
        answer = {"ordinary": "", "generic_yes": "yes", "absent": "nomic-runtime"}.get(kind, "nomic-runtime")
        selected = [answer, "/fixture/plan", "f" * 64 if kind == "wrong_digest" else plan_sha,
                    "/fixture/stage", "/fixture/review", "/fixture/gh.exe",
                    "/fixture/" + sut._ARCHIVE_NAME, "/fixture/bundle", "/fixture/scratch",
                    "yes" if kind == "generic_confirm" else "PUBLISH " + ("f" * 64 if kind == "stale_confirm" else plan_sha)]
        files = {Path("/fixture/plan"): plan_raw, Path("/fixture/stage"): stage, Path("/fixture/review"): review}
        stream = SimpleNamespace(isatty=lambda: kind != "noninteractive")
        fake_os = SimpleNamespace(name="nt")

        def receipt(path, digest):
            raw = files[path]
            return raw, sut._read_receipt(raw, digest)

        def verify(path, size, digest):
            expected = {"gh.exe": (sut._GH_SIZE, sut._GH_SHA), sut._ARCHIVE_NAME: (sut._ARCHIVE_SIZE, sut._ARCHIVE_SHA),
                        "bundle": (sut._BUNDLE_SIZE, sut._BUNDLE_SHA)}
            self.assertEqual((size, digest), expected[path.name])
            if kind == "wrong_bundle" and path.name == "bundle":
                raise ValueError("fixture wrong bundle")

        with ExitStack() as stack:
            for name, value in {
                "Path": Path, "os": fake_os, "platform": SimpleNamespace(machine=lambda: "AMD64"),
                "sys": SimpleNamespace(stdin=stream, stdout=stream),
                "_stock_spec": lambda: SimpleNamespace(catalog_roster_sha256="c" * 64),
                "_exists": lambda p: p == candidate and kind != "absent",
                "_directory": lambda p: p, "_configuration": lambda p: ({"server": {"state_dir": str(state)}}, ()),
                "read_install_identity": lambda p: owner,
                "read_state_owner_identity": lambda p: owner if kind != "wrong_owner" else None,
                "_read_selected_receipt": receipt,
                "_ordinary_file": lambda *p: None, "_verify_file": verify,
            }.items():
                stack.enter_context(patch.object(sut, name, value))
            inp = stack.enter_context(patch("builtins.input", side_effect=selected))
            stack.enter_context(patch("builtins.print"))
            execute = stack.enter_context(patch.object(
                canonical, "_execute_owner_approved_nomic_cpu_runtime_publication",
                return_value={"publication_performed": True, "activation_allowed": False},
            ))
            rc = sut.maybe_run_local_nomic_cpu_maintenance(install, install / "config.toml", state)
        if kind in {"noninteractive", "ordinary", "absent"}:
            self.assertIsNone(rc)
            self.assertEqual(inp.call_count, int(kind == "ordinary"))
        else:
            self.assertEqual(rc, 2)
        execute.assert_not_called()

    def test_normal_setup_and_noninteractive_unchanged(self):
        for kind in ("ordinary", "absent", "noninteractive"):
            with self.subTest(kind=kind):
                self._case(kind)

    def test_wrong_consent_scope_and_pins_never_call_transaction(self):
        for kind in ("generic_yes", "generic_confirm", "wrong_digest", "wrong_scope",
                     "wrong_owner", "stale_confirm", "wrong_bundle"):
            with self.subTest(kind=kind):
                self._case(kind)


class StoppedManagerTests(unittest.TestCase):
    def _case(self, kind):
        install, state = Path("/fixture/install"), Path("/fixture/state")
        owner = SimpleNamespace(install_id="fixture-owner", install_root=install)
        lease = SimpleNamespace(require_active=lambda p: state)
        layers = (b"defaults", b"config", None)
        cfg = {"server": {"port": 11435, "state_dir": str(state)},
               "headless": {"respect_disabled_marker": kind != "disabled_policy_false"}}
        marker = b"disabled 1799000001.1\n"
        row = dict(pid=101, executable="/fixture/python", creation_identity="start",
                   creation_identity_type="win32", role="hub", state_dir=str(state))
        supervisor = {**row, "pid": 102, "role": "supervisor"}
        files = {"service.disabled": marker,
                 "supervisor.status.json": _raw({"state": "stopping", "pid": 102, "hub_pid": 101,
                                                "supervisor_owner": supervisor, "hub_owner": row})}
        if kind in {"retained_dead", "pid_mismatch", "owner_unknown", "incomplete"}:
            files["hub.owner.json"] = _raw(row)
            if kind != "incomplete":
                files["hub.pid"] = b"100" if kind == "pid_mismatch" else b"101"
        if kind == "missing_marker":
            del files["service.disabled"]
        if kind == "malformed_marker":
            files["service.disabled"] = b""
        if kind == "wrong_state":
            cfg["server"]["state_dir"] = "/foreign"
        if kind == "status_absent":
            del files["supervisor.status.json"]
        if kind == "status_malformed":
            files["supervisor.status.json"] = _raw({"pid": 102})
        count = 0

        def read(path):
            nonlocal count
            if path.name == "service.disabled":
                count += 1
                if kind == "marker_changed" and count > 1:
                    return b"disabled 1799000002.1\n"
            return files.get(path.name)

        with ExitStack() as stack:
            for name, value in {
                "Path": Path, "_configuration": lambda p: (cfg, layers), "_read_regular_bytes": read,
                "validate_runtime_identity": lambda *a: owner if kind != "owner_changed" else None,
                "process_is_alive": lambda p: True if kind == "alive" else None if kind == "owner_unknown" else False,
                "process_owner_state": lambda *a: "stale",
                "find_listening_pid": lambda p: 123 if kind == "listener" else None,
            }.items():
                stack.enter_context(patch.object(sut, name, value))
            if kind in {"stopped", "retained_dead"}:
                self.assertEqual(sut._require_stopped_manager(lease, install, owner, state), (layers, marker))
            else:
                with self.assertRaises(ValueError):
                    sut._require_stopped_manager(lease, install, owner, state)

    def test_stopped_manager_receipt_and_negative_states(self):
        for kind in ("stopped", "retained_dead", "alive", "owner_unknown", "incomplete", "pid_mismatch",
                     "missing_marker", "malformed_marker", "disabled_policy_false", "wrong_state",
                     "status_absent", "status_malformed", "owner_changed", "marker_changed", "listener"):
            with self.subTest(kind=kind):
                self._case(kind)


if __name__ == "__main__":
    unittest.main()
