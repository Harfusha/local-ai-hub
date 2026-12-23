import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("module", [
    "app_runtime", "app_status", "app_bundle", "app_laya_runtime", "app_laya_observation", "app",
])
def test_app_mixins_can_be_imported_first(module):
    source = Path(__file__).resolve().parents[2] / "src"
    env = dict(os.environ, PYTHONPATH=str(source), PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(
        [sys.executable, "-c", f"import local_ai_hub.{module}; from local_ai_hub.app import LocalAIApp"],
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
