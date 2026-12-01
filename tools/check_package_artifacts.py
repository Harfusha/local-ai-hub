"""Verify built wheel/sdist contents against source and the desktop cutover.

This offline gate reads archives without installing or extracting them. It catches
stale build-directory modules, omitted runtime assets and incomplete desktop or
provider source bundles before an installed-wheel smoke or release publication.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
import sys
import tarfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.check_desktop_cutover import FORBIDDEN_FILES


def required_contents(root: Path) -> tuple[dict[str, bytes], dict[str, bytes]]:
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    distribution = project["project"]["name"].replace("-", "_")
    version = project["project"]["version"]
    package = root / "src" / "local_ai_hub"
    runtime = set(package.rglob("*.py"))
    runtime.update(package.glob("grammars/*.gbnf"))
    runtime.update(package.glob("data/*.json"))
    runtime.update((package / "defaults.toml", package / "automation_browser.js",
                    package / "repo_plan" / "repo-plan.v1.schema.json"))
    wheel = {path.relative_to(root / "src").as_posix(): path.read_bytes() for path in runtime}
    source = {path.relative_to(root).as_posix(): path.read_bytes() for path in runtime}
    for destination, paths in project["tool"]["setuptools"].get("data-files", {}).items():
        for name in paths:
            path = root / name
            wheel[f"{distribution}-{version}.data/data/{destination}/{path.name}"] = path.read_bytes()
            source[name] = path.read_bytes()
    for directory, suffixes in (
        ("desktop", {".rs", ".toml", ".lock", ".ttf", ".txt"}),
        ("plugins", {".py", ".json", ".md", ".mdc", ".yaml", ".yml", ".js", ".cjs"}),
    ):
        for path in (root / directory).rglob("*"):
            if path.is_file() and path.suffix in suffixes and "target" not in path.relative_to(root).parts:
                source[path.relative_to(root).as_posix()] = path.read_bytes()
    for name in ("pyproject.toml", "MANIFEST.in", "requirements-core.txt", "LICENSE"):
        source[name] = (root / name).read_bytes()
    return wheel, source


def _compare_contents(
    names: Iterable[str], read: Callable[[str], bytes], required: dict[str, bytes], label: str,
) -> list[str]:
    counts = Counter(iter(names))
    errors: list[str] = []
    for name, count in counts.items():
        canonical = "src/" + name if name.startswith("local_ai_hub/") else name
        if canonical in FORBIDDEN_FILES or canonical.startswith("src/local_ai_hub/ui_static/"):
            errors.append(f"{label}: retired frontend payload: {name}")
        if count != 1:
            errors.append(f"{label}: duplicate archive member: {name}")
    for name in required.keys() - counts.keys():
        errors.append(f"{label}: missing build input or runtime asset: {name}")
    # Read in archive order: seeking backwards in a compressed tar archive would
    # repeatedly decompress its prefix for every source file.
    for name in counts:
        if name in required and read(name) != required[name]:
            errors.append(f"{label}: archived bytes differ from source: {name}")
    return errors


def violations(root: Path, directory: Path) -> list[str]:
    wheels = sorted(directory.glob("local_ai_hub-*.whl"))
    sources = sorted(directory.glob("local_ai_hub-*.tar.gz"))
    if len(wheels) != 1 or len(sources) != 1:
        return [f"Expected exactly one Hub wheel and one sdist; found {len(wheels)} wheel(s), {len(sources)} sdist(s)"]
    wheel_required, source_required = required_contents(root)
    with zipfile.ZipFile(wheels[0]) as wheel:
        errors = _compare_contents(wheel.namelist(), wheel.read, wheel_required, wheels[0].name)
    with tarfile.open(sources[0], "r:gz") as source:
        prefix = sources[0].name.removesuffix(".tar.gz") + "/"
        files = [member for member in source.getmembers() if member.isfile()]
        members = {member.name.removeprefix(prefix): member for member in files}

        def read(name: str) -> bytes:
            stream = source.extractfile(members[name])
            if stream is None:
                raise ValueError(f"Unreadable source archive member: {name}")
            with stream:
                return stream.read()

        errors.extend(_compare_contents(
            (member.name.removeprefix(prefix) for member in files), read, source_required, sources[0].name,
        ))
    return sorted(errors)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory containing the built Hub wheel and source archive")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        errors = violations(args.root.resolve(), args.directory.resolve())
    except (OSError, ValueError, KeyError, tarfile.TarError, zipfile.BadZipFile) as exc:
        errors = [str(exc)]
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Wheel and sdist match runtime/provider/desktop sources and contain no retired frontend payload.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
