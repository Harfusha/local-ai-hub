"""Portable CLI timing report controls. No real Cargo, install or launch."""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import desktop_cargo as adapter


class DesktopCargoTimingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def invoke(self, args, env=None, returncode=0):
        calls = []
        out, err = io.StringIO(), io.StringIO()
        env = dict(env or {})
        def fake_run(command, **kwargs):
            calls.append((list(command), kwargs))
            return SimpleNamespace(returncode=returncode)
        with patch.object(adapter, "ROOT", self.root), \
                patch.dict(os.environ, env, clear=True), \
                patch.object(adapter.subprocess, "run", side_effect=fake_run), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = adapter.main(args)
            self.assertEqual(dict(os.environ), env)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["cwd"], self.root)
        return code, calls[0], out.getvalue(), err.getvalue()

    def test_timing_opt_in_keeps_release_and_existing_target(self):
        env = {"CARGO_TARGET_DIR": "existing-cache", "CARGO_BUILD_JOBS": "1"}
        code, (command, kwargs), out, _ = self.invoke(["--timings"], env)
        self.assertEqual(code, 0)
        self.assertEqual(command, ["cargo", "build", "--manifest-path", "desktop/Cargo.toml",
                                   "--release", "--locked", "--timings"])
        self.assertEqual(kwargs["env"], env)
        self.assertIn("Desktop release build finished; no installation or launch performed.", out)

    def test_debug_offline_timing_does_not_change_profile_or_start_second_build(self):
        code, (command, kwargs), out, _ = self.invoke(["--debug", "--offline", "--timings"])
        self.assertEqual(code, 0)
        self.assertEqual(command, ["cargo", "build", "--manifest-path", "desktop/Cargo.toml",
                                   "--locked", "--offline", "--timings"])
        self.assertEqual(kwargs["env"]["CARGO_BUILD_JOBS"], "1")
        self.assertIn("Desktop debug build finished; no installation or launch performed.", out)

    def test_default_does_not_write_optional_timing_report(self):
        code, (command, _), out, _ = self.invoke([])
        self.assertEqual(code, 0)
        self.assertEqual(command, ["cargo", "build", "--manifest-path", "desktop/Cargo.toml",
                                   "--release", "--locked"])
        self.assertNotIn("--timings", command)
        self.assertIn("Desktop release build finished", out)

    def test_adaptive_timing_hold_never_retries_direct_cargo_or_claims_completion(self):
        python = self.root / "fake-python.exe"
        launcher = self.root / "fake-adaptive.py"
        python.touch()
        launcher.touch()
        env = {"ADAPTIVE_CARGO_PYTHON": str(python), "ADAPTIVE_CARGO_LAUNCHER": str(launcher),
               "CARGO_TARGET_DIR": "existing-cache", "CARGO_BUILD_JOBS": "1"}
        code, (command, kwargs), out, err = self.invoke(["--offline", "--timings"], env, 75)
        self.assertEqual(code, 75)
        self.assertEqual(command, [str(python), "-B", str(launcher), "--project", "hub", "--max-jobs", "4", "--",
                                   "build", "--manifest-path", str(self.root / "desktop/Cargo.toml"),
                                   "--release", "--locked", "--offline", "--timings"])
        self.assertEqual(kwargs["env"], env)
        self.assertEqual(out, "")
        self.assertIn("HOLD; no direct retry", err)

    def test_failed_direct_timing_build_does_not_claim_report_or_completion(self):
        code, (command, _), out, _ = self.invoke(["--timings"], returncode=1)
        self.assertEqual(code, 1)
        self.assertIn("--timings", command)
        self.assertEqual(out, "")


if __name__ == "__main__":
    unittest.main()
