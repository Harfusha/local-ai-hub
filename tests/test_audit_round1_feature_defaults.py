from __future__ import annotations

import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_readme_links_to_canonical_feature_defaults():
    defaults_path = REPO_ROOT / "src" / "local_ai_hub" / "defaults.toml"
    readme_path = REPO_ROOT / "README.md"

    with open(defaults_path, "rb") as f:
        defaults = tomllib.load(f)

    features = defaults.get("features", {})
    assert features.get("enriched_search") is True
    assert features.get("batch_replacement") is True
    assert features.get("diagnostic_artifacts") is True
    assert features.get("local_diagnostic_dispatch") is False

    readme_text = readme_path.read_text(encoding="utf-8")

    assert "[`src/local_ai_hub/defaults.toml`](src/local_ai_hub/defaults.toml)" in readme_text
    assert "Cost-bearing adoption capabilities are disabled by default" not in readme_text
