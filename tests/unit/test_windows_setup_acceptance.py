from __future__ import annotations

import subprocess
import unittest
from pathlib import Path
from unittest.mock import call, patch

from tools import windows_setup_acceptance


class WindowsSetupAcceptanceTeardownTests(unittest.TestCase):
    def test_stops_owned_service_before_uninstalling_it(self) -> None:
        python = Path("C:/install/.venv/Scripts/python.exe")
        service = Path("C:/install/tools/service.py")
        config = Path("C:/install/config.toml")
        install = Path("C:/install")
        env = {**windows_setup_acceptance.os.environ, "LOCAL_AI_CONFIG": str(config)}

        with patch.object(
            windows_setup_acceptance.subprocess,
            "run",
            side_effect=[
                subprocess.CompletedProcess([], 0, stdout="", stderr=""),
                subprocess.CompletedProcess([], 0, stdout="", stderr=""),
            ],
        ) as run:
            windows_setup_acceptance.teardown_service(python, service, config, install)

        self.assertEqual(
            run.call_args_list,
            [
                call([str(python), str(service), "stop"], check=False, timeout=60, cwd=install, env=env,
                     capture_output=True, text=True),
                call([str(python), str(service), "uninstall"], check=False, timeout=45, cwd=install, env=env),
            ],
        )

    def test_accepts_nonzero_stop_when_owned_processes_are_verified_stopped(self) -> None:
        with patch.object(
            windows_setup_acceptance.subprocess,
            "run",
            side_effect=[
                subprocess.CompletedProcess([], 1, stdout='{"stopped": true}', stderr=""),
                subprocess.CompletedProcess([], 0, stdout="", stderr=""),
            ],
        ) as run:
            windows_setup_acceptance.teardown_service(
                Path("C:/install/python.exe"), Path("C:/install/service.py"),
                Path("C:/install/config.toml"), Path("C:/install"),
            )

        self.assertEqual(run.call_count, 2)

    def test_reports_unverified_failed_stop_after_still_attempting_uninstall(self) -> None:
        with patch.object(
            windows_setup_acceptance.subprocess,
            "run",
            side_effect=[
                subprocess.CompletedProcess([], 1, stdout='{"stopped": false}', stderr=""),
                subprocess.CompletedProcess([], 0, stdout="", stderr=""),
            ],
        ) as run:
            with self.assertRaisesRegex(RuntimeError, r"service stop failed \(1\)"):
                windows_setup_acceptance.teardown_service(
                    Path("C:/install/python.exe"), Path("C:/install/service.py"),
                    Path("C:/install/config.toml"), Path("C:/install"),
                )

        self.assertEqual(run.call_count, 2)


if __name__ == "__main__":
    unittest.main()
