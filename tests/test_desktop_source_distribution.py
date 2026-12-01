"""The source archive must be sufficient to rebuild the embedded desktop UI."""

from __future__ import annotations

from pathlib import Path
import re
import tomllib
from types import SimpleNamespace

from packaging.requirements import Requirement
from setuptools.command.egg_info import FileList


ROOT = Path(__file__).resolve().parents[1]


def test_sdist_manifest_includes_rust_embedded_resources_and_licenses():
    sources = list((ROOT / "desktop" / "src").rglob("*.rs"))
    resources = set()
    for source in sources:
        for reference in re.findall(r'include_(?:bytes|str)!\(\s*"([^"\n]+)"\s*\)', source.read_text(encoding="utf-8")):
            resource = (source.parent / reference).resolve()
            assert resource.is_file(), f"Missing Rust compile-time resource: {resource}"
            resources.add(resource.relative_to(ROOT))
    assert resources, "The desktop should embed its fonts in the binary"

    licenses = {path.relative_to(ROOT) for path in (ROOT / "desktop" / "licenses").rglob("*") if path.is_file()}
    assert licenses, "Embedded desktop assets must retain their licenses"
    required = {str(path) for path in resources | licenses}
    required.update(str(source.relative_to(ROOT)) for source in sources)
    required.update((str(Path("desktop/Cargo.toml")), str(Path("desktop/Cargo.lock"))))

    # Apply setuptools' real MANIFEST.in rules to the complete required desktop
    # inputs. This also catches later excludes/prunes that remove an included asset.
    manifest = FileList()
    manifest.allfiles = sorted(required)
    for line in (ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            manifest.process_template_line(line)

    assert required <= set(manifest.files), f"Desktop source archive omits: {sorted(required - set(manifest.files))}"


def test_managed_installer_and_package_declare_identical_core_dependencies():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    package_requirements = {Requirement(value) for value in project["dependencies"]}
    installer_requirements = {
        Requirement(line.strip())
        for line in (ROOT / "requirements-core.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert installer_requirements == package_requirements


def test_cutover_guard_detects_ignored_dashboard_assets(tmp_path, monkeypatch):
    from tools import check_desktop_cutover

    monkeypatch.setattr(check_desktop_cutover.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout=b""))
    workflow = tmp_path / ".github/workflows/ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("name: CI\n", encoding="utf-8")
    assets = tmp_path / "src/local_ai_hub/ui_static/dist"
    assets.mkdir(parents=True)
    (assets / "dashboard.js").write_text("old bundle", encoding="utf-8")

    assert "Retired frontend directory exists: src/local_ai_hub/ui_static" in check_desktop_cutover.violations(tmp_path)
