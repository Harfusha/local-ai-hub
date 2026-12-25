"""One-time installed dependency evidence for a code-only managed setup update."""

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence


def _regular_file(path: Path) -> bool:
    try:
        return path.is_file() and all(
            not item.is_symlink() and not getattr(item.lstat(), "st_file_attributes", 0) & 0x400
            for item in (path, *path.parents)
        )
    except OSError:
        return False


def dependency_manifest_digests(root: Path, names: Sequence[str]) -> dict[str, str]:
    """Small existing setup-report receipt; no models, packages or user data hashed."""
    result: dict[str, str] = {}
    for name in names:
        if not isinstance(name, str) or Path(name).name != name or not name:
            continue
        path = root / name
        try:
            if _regular_file(path) and path.stat().st_size <= 256 * 1024:
                result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
    return result


def unchanged_dependency_manifests(installed: Path, incoming: Path, names: Sequence[str]) -> bool:
    """Only exact selected, bounded local manifests authorize unchanged dependency reuse."""
    try:
        current = dependency_manifest_digests(incoming, names)
        if not names or set(current) != set(names):
            return False
        if installed.resolve() != incoming.resolve():
            return dependency_manifest_digests(installed, names) == current
        # When source and install are the same checkout, comparing a file to
        # itself says nothing about the previous installation. Use its last
        # successful setup receipt instead; legacy/missing receipts fail closed.
        report = installed / "setup-report.json"
        if not _regular_file(report) or report.stat().st_size > 256 * 1024:
            return False
        previous = json.loads(report.read_text(encoding="utf-8"))
        if (previous.get("status") not in {"completed", "completed_with_manual_steps"}
                or re.fullmatch(r"[0-9a-f]{40}", str(previous.get("source_revision", ""))) is None
                or not isinstance(previous.get("dependency_manifest_digests"), dict)):
            return False
        recorded = previous["dependency_manifest_digests"]
        return all(recorded.get(name) == digest for name, digest in current.items())
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def installed_requirements_satisfied(requirements: Iterable[str], *,
                                     lookup: Callable[[str], Any] = importlib.metadata.distribution) -> bool:
    """Validate already-installed versions and their selected transitive extras, without resolving or installing."""
    try:
        from packaging.requirements import Requirement
        from packaging.utils import canonicalize_name

        def parse(value: str):
            return Requirement(value)

        pending = [req for line in requirements if line.strip() and not line.lstrip().startswith("#")
                   for req in (parse(line.strip()),) if req.marker is None or req.marker.evaluate({"extra": ""})]
        expanded: set[tuple[str, tuple[str, ...]]] = set()
        while pending:
            req = pending.pop()
            if req.url is not None:
                return False
            name = canonicalize_name(req.name)
            dist = lookup(name)
            if not req.specifier.contains(dist.version):
                return False
            extras = tuple(sorted(canonicalize_name(value) for value in req.extras))
            declared = {canonicalize_name(value) for value in (dist.metadata.get_all("Provides-Extra") or [])}
            if not set(extras).issubset(declared):
                return False
            key = name, extras
            if key in expanded:
                continue
            expanded.add(key)
            for value in dist.requires or ():
                dependency = parse(value)
                if dependency.marker is None or any(dependency.marker.evaluate({"extra": extra}) for extra in ("", *extras)):
                    pending.append(dependency)
        return True
    except (ImportError, ValueError, TypeError, AttributeError, importlib.metadata.PackageNotFoundError):
        return False
    except Exception:
        # Invalid platform markers or unreadable distribution metadata are not
        # evidence that an old environment is healthy. Use the normal setup.
        return False


def verify_selected_environment_groups(python: Path, environment: Path,
                                       groups: dict[str, Sequence[Path]], *,
                                       hub_module: Path | None = None, hub_version: str | None = None,
                                       extra_requirements: Sequence[str] = (),
                                       absent_packages: Sequence[str] = ()) -> frozenset[str] | None:
    """One actual managed-interpreter probe; None means the prior identity is unverified."""
    try:
        if not python.is_file() or not environment.is_dir() or sum(map(len, groups.values())) > 16:
            return None
        requirements = {}
        for name, manifests in groups.items():
            lines = []
            for path in manifests:
                if not _regular_file(path) or path.stat().st_size > 256 * 1024:
                    return None
                lines.extend(path.read_text(encoding="utf-8").splitlines())
            requirements[name] = lines
        request = {"prefix": str(environment.resolve(strict=True)), "python_version": list(sys.version_info[:2]),
                   "groups": requirements, "extra_requirements": list(extra_requirements),
                   "hub_module": str(hub_module.resolve(strict=True)) if hub_module is not None else None,
                   "hub_version": hub_version, "absent_packages": list(absent_packages)}
        result = subprocess.run([str(python), "-I", "-B", str(Path(__file__).resolve())],
            input=json.dumps(request), encoding="utf-8", errors="replace", capture_output=True,
            timeout=60, check=False, **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
        verified = json.loads(result.stdout).get("verified_groups") if result.returncode == 0 else None
        if (isinstance(verified, list) and all(isinstance(name, str) for name in verified)
                and set(verified).issubset(groups)):
            return frozenset(verified)
        return None
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError):
        return None


def verify_selected_environment(python: Path, environment: Path, manifests: Sequence[Path], *,
                                hub_module: Path | None = None, hub_version: str | None = None,
                                extra_requirements: Sequence[str] = (),
                                absent_packages: Sequence[str] = ()) -> bool:
    return verify_selected_environment_groups(python, environment, {"all": manifests},
        hub_module=hub_module, hub_version=hub_version, extra_requirements=extra_requirements,
        absent_packages=absent_packages) == frozenset(("all",))


def _probe(request: dict[str, Any]) -> list[str] | None:
    if (Path(sys.prefix).resolve(strict=True) != Path(request["prefix"]).resolve(strict=True)
            or list(sys.version_info[:2]) != request["python_version"]):
        return None
    if request["hub_module"] is not None:
        spec = importlib.util.find_spec("local_ai_hub")
        if (spec is None or not spec.origin
                or Path(spec.origin).resolve(strict=True) != Path(request["hub_module"]).resolve(strict=True)
                or importlib.metadata.version("local-ai-hub") != request["hub_version"]):
            return None
    for name in request["absent_packages"]:
        try:
            importlib.metadata.distribution(name)
            return None
        except importlib.metadata.PackageNotFoundError:
            pass
    if not installed_requirements_satisfied(request["extra_requirements"]):
        return None
    return [name for name, requirements in request["groups"].items()
            if installed_requirements_satisfied(requirements)]


if __name__ == "__main__":
    try:
        verified = _probe(json.load(sys.stdin))
    except Exception:
        verified = None
    print(json.dumps({"verified_groups": verified}))
    raise SystemExit(0 if verified is not None else 1)
