"""Keep local build and release preparation independent of release-only pins."""

from __future__ import annotations

import json
import tomllib
from datetime import date
from pathlib import Path

import pytest

from tools.prepare_release import prepare_release


def _release_root(root: Path, version: str) -> Path:
    package = root / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        f'[project]\nversion = "{version}"\n', encoding="utf-8"
    )
    (package / "__init__.py").write_text(
        f'__version__ = "{version}"\n', encoding="utf-8"
    )
    (root / "RELEASE.json").write_text(
        json.dumps({"version": version}), encoding="utf-8"
    )
    (root / "README.md").write_text(
        f"**Release status:** stable release **{version}**.\n"
        f"Local AI Hub **{version}**\nLocal AI Hub {version} ",
        encoding="utf-8",
    )
    (root / "CHANGELOG.md").write_text("# Changelog\n\n", encoding="utf-8")
    return root


def test_local_build_requirements_do_not_need_manual_hash_pins() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    requirements = project["build-system"]["requires"]

    assert requirements
    assert all("--hash" not in item and "sha256:" not in item.casefold() for item in requirements)


def test_local_release_preparation_works_without_manual_hash_pin(tmp_path: Path) -> None:
    root = _release_root(tmp_path, "8.2.1")

    assert prepare_release(root, "patch", [], date(2026, 12, 13)) == "v8.2.2"


def test_local_release_preparation_rejects_invalid_revision(tmp_path: Path) -> None:
    root = _release_root(tmp_path, "8.2.invalid")

    with pytest.raises(ValueError, match="invalid stable SemVer"):
        prepare_release(root, "patch", [], date(2026, 12, 13))
