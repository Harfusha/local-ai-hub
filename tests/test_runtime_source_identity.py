from pathlib import Path
import tomllib

import pytest

from local_ai_hub.runtime_source_identity import _package_resource, package_source_fingerprint


def test_fingerprint_covers_packaged_resources(tmp_path):
    package = tmp_path / "local_ai_hub"
    package.mkdir()
    (package / "__init__.py").write_bytes(b"")
    baseline = package_source_fingerprint(package)
    for name in ("defaults.toml", "automation_browser.js", "grammars/card.gbnf",
                 "data/model.json", "data/qualified_recipes/stock.json", "repo_plan/repo-plan.v1.schema.json"):
        path = package / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"original")
        before = package_source_fingerprint(package)
        assert before != baseline
        path.write_bytes(b"changed")
        assert package_source_fingerprint(package) != before
        path.unlink()
    cache = package / "__pycache__"
    cache.mkdir()
    (cache / "cached.py").write_bytes(b"ignored")
    (package / "scratch.txt").write_bytes(b"ignored")
    assert package_source_fingerprint(package) == baseline


def test_packaged_resource_links_are_rejected(tmp_path):
    package = tmp_path / "local_ai_hub"
    package.mkdir()
    (package / "__init__.py").write_bytes(b"")
    outside = tmp_path / "outside"
    outside.write_bytes(b"private")
    try:
        (package / "defaults.toml").symlink_to(outside)
    except OSError:
        pytest.skip("symlink creation unavailable")
    with pytest.raises(ValueError, match="invalid runtime source file"):
        package_source_fingerprint(package)


def test_resource_patterns_follow_package_data_contract():
    root = Path(__file__).resolve().parents[1]
    with (root / "pyproject.toml").open("rb") as stream:
        package_data = tomllib.load(stream)["tool"]["setuptools"]["package-data"]
    expected = {"local_ai_hub": {"defaults.toml", "automation_browser.js", "grammars/*.gbnf",
                                 "data/*.json", "data/qualified_recipes/*.json"},
                "local_ai_hub.repo_plan": ["repo-plan.v1.schema.json"]}
    assert set(package_data["local_ai_hub"]) == expected["local_ai_hub"]
    assert package_data["local_ai_hub.repo_plan"] == expected["local_ai_hub.repo_plan"]
    for name in ("defaults.toml", "automation_browser.js", "grammars/card.gbnf",
                 "data/model.json", "data/qualified_recipes/stock.json", "repo_plan/repo-plan.v1.schema.json"):
        assert _package_resource(Path(name))
    for name in ("data/other/stock.json", "data/qualified_recipes/local/stock.json",
                 "data/qualified_recipes/stock.json.tmp", "qualified_recipes/stock.json"):
        assert not _package_resource(Path(name))
