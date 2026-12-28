"""Portable fast desktop check controls. No real Cargo, install, or launch."""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

from tools import desktop_cargo as adapter


CHECK = ["check", "--manifest-path", "desktop/Cargo.toml", "--locked"]
RELEASE = ["build", "--manifest-path", "desktop/Cargo.toml", "--release", "--locked"]
DEBUG = ["build", "--manifest-path", "desktop/Cargo.toml", "--locked"]


class DesktopCargoCheckTests(unittest.TestCase):
    def setUp(self):
        # No checkout, launcher, artifacts or temporary files need to exist.
        self.root = Path.cwd().resolve() / "synthetic-hub-checkout"

    def invoke(self, args, env=None, returncode=0):
        calls = []
        out, err = io.StringIO(), io.StringIO()
        env = dict(env or {})

        def fake_run(command, **kwargs):
            calls.append((list(command), kwargs))
            return SimpleNamespace(returncode=returncode)

        # The existing adapter's ordinary-file admission has separate tests.
        # This fixture isolates the CLI dispatch and exact approved-path use.
        with patch.object(adapter, "ROOT", self.root), \
                patch.dict(os.environ, env, clear=True), \
                patch.object(adapter, "_approved_launcher_file", side_effect=Path) as approved, \
                patch.object(adapter.subprocess, "run", side_effect=fake_run), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = adapter.main(args)
            except SystemExit as exc:
                code = exc.code
            self.assertEqual(dict(os.environ), env)
            validated = approved.call_args_list

        for _, kwargs in calls:
            self.assertEqual(kwargs["cwd"], self.root)
            self.assertIsNot(kwargs["env"], os.environ)
        return code, calls, out.getvalue(), err.getvalue(), validated

    def adaptive_env(self):
        return {
            "ADAPTIVE_CARGO_PYTHON": str(self.root / "approved-python.exe"),
            "ADAPTIVE_CARGO_LAUNCHER": str(self.root / "approved-launcher.py"),
            "CARGO_TARGET_DIR": "existing-cache",
            "CARGO_BUILD_TARGET_DIR": "existing-cache",
            "CARGO_BUILD_BUILD_DIR": "existing-cache",
            "CARGO_BUILD_JOBS": "1",
        }

    def test_explicit_check_uses_dev_metadata_without_release_or_build(self):
        env = {"CARGO_TARGET_DIR": "existing-cache"}
        code, calls, out, err, validated = self.invoke(["--check"], env)
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], ["cargo", *CHECK])
        self.assertEqual(calls[0][1]["env"], {**env, "CARGO_BUILD_JOBS": "1"})
        self.assertEqual(validated, [])
        self.assertEqual(err, "")
        self.assertIn("Desktop source check finished", out)
        self.assertIn("no desktop executable built or tests run", out)
        self.assertNotIn("build finished", out)

    def test_offline_timings_check_preserves_existing_child_environment(self):
        env = {
            "CARGO_TARGET_DIR": "existing-cache",
            "CARGO_BUILD_TARGET_DIR": "existing-cache",
            "CARGO_BUILD_BUILD_DIR": "existing-cache",
            "CARGO_BUILD_JOBS": "1",
            "RUSTFLAGS": "existing-flags",
            "CARGO_PROFILE_DEV_DEBUG": "existing-profile-value",
        }
        code, calls, _, _, _ = self.invoke(["--check", "--offline", "--timings"], env)
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], ["cargo", *CHECK, "--offline", "--timings"])
        self.assertEqual(calls[0][1]["env"], env)

    def test_adaptive_check_binds_same_project_manifest_target_and_job_authority(self):
        env = self.adaptive_env()
        code, calls, out, _, validated = self.invoke(["--check", "--offline"], env)
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        expected = CHECK.copy()
        expected[2] = str(self.root / "desktop/Cargo.toml")
        self.assertEqual(calls[0][0], [
            env["ADAPTIVE_CARGO_PYTHON"], "-B", env["ADAPTIVE_CARGO_LAUNCHER"],
            "--project", "hub", "--max-jobs", "4", "--", *expected, "--offline",
        ])
        self.assertEqual(calls[0][1]["env"], env)
        self.assertEqual(validated, [
            call(env["ADAPTIVE_CARGO_PYTHON"]), call(env["ADAPTIVE_CARGO_LAUNCHER"]),
        ])
        self.assertIn("Desktop source check finished", out)

    def test_adaptive_check_hold_is_not_retried_or_reported_complete(self):
        env = self.adaptive_env()
        code, calls, out, err, _ = self.invoke(["--check", "--timings"], env, 75)
        self.assertEqual(code, 75)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0][8:], [
            "check", "--manifest-path", str(self.root / "desktop/Cargo.toml"),
            "--locked", "--timings",
        ])
        self.assertEqual(out, "")
        self.assertIn("HOLD; no direct retry", err)

    def test_failed_direct_check_does_not_claim_success(self):
        code, calls, out, _, _ = self.invoke(["--check"], returncode=1)
        self.assertEqual(code, 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], ["cargo", *CHECK])
        self.assertEqual(out, "")

    def test_partial_adaptive_check_fails_closed_before_subprocess(self):
        env = self.adaptive_env()
        del env["ADAPTIVE_CARGO_LAUNCHER"]
        code, calls, out, err, validated = self.invoke(["--check"], env)
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        self.assertEqual(validated, [])
        self.assertEqual(out, "")
        self.assertIn("Desktop check could not start", err)
        self.assertIn("Set both ADAPTIVE_CARGO_PYTHON and ADAPTIVE_CARGO_LAUNCHER", err)

    def test_check_and_debug_are_mutually_exclusive_before_dispatch(self):
        for args in (["--check", "--debug"], ["--debug", "--check"]):
            with self.subTest(args=args):
                code, calls, out, err, validated = self.invoke(args)
                self.assertEqual(code, 2)
                self.assertEqual(calls, [])
                self.assertEqual(validated, [])
                self.assertEqual(out, "")
                self.assertIn("not allowed with argument", err)

    def test_default_and_debug_builds_keep_exact_prior_argv_and_success(self):
        for args, expected, profile in (
            ([], RELEASE, "release"),
            (["--debug", "--offline", "--timings"], [*DEBUG, "--offline", "--timings"], "debug"),
        ):
            with self.subTest(args=args):
                code, calls, out, _, _ = self.invoke(args)
                self.assertEqual(code, 0)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][0], ["cargo", *expected])
                self.assertIn(f"Desktop {profile} build finished; no installation or launch performed.", out)

    def test_help_names_check_without_dispatch(self):
        code, calls, out, _, validated = self.invoke(["--help"])
        self.assertEqual(code, 0)
        self.assertEqual(calls, [])
        self.assertEqual(validated, [])
        self.assertIn("--check", out)
        self.assertIn("Type-check the desktop", out)


if __name__ == "__main__":
    unittest.main()
