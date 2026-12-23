from pathlib import Path
import tomllib

import pytest


@pytest.mark.parametrize("path", ["defaults.toml", "src/local_ai_hub/defaults.toml"])
def test_startup_prewarm_is_opt_in(path):
    root = Path(__file__).resolve().parents[2]
    with (root / path).open("rb") as stream:
        config = tomllib.load(stream)
    assert config["prewarm"]["enabled"] is False
