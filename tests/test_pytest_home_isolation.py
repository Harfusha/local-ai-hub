"""Default Hub configuration must remain isolated in test subprocesses."""

import json
import os
import subprocess
import sys
from pathlib import Path


def test_subprocess_without_config_uses_test_home():
    env = os.environ.copy()
    env.pop("LOCAL_AI_CONFIG", None)
    source = Path(__file__).resolve().parents[1] / "src"
    script = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); "
        "from local_ai_hub.config import load_config; "
        "print(json.dumps(load_config(probe_hardware=False)['_config_path']))"
    )
    output = subprocess.check_output(
        [sys.executable, "-B", "-c", script, str(source)], env=env, text=True
    )
    assert Path(json.loads(output)) == Path.home() / ".local-ai-hub" / "config.toml"
