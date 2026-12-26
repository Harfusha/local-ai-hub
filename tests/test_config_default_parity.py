import tomllib
from pathlib import Path


def test_checkout_and_packaged_defaults_have_the_same_values():
    root = Path(__file__).resolve().parents[1]
    checkout = tomllib.loads((root / "defaults.toml").read_text(encoding="utf-8"))
    packaged = tomllib.loads((root / "src/local_ai_hub/defaults.toml").read_text(encoding="utf-8"))
    assert checkout == packaged
    assert checkout["llama_cpp"]["models"] == {}
