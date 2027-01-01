"""Fingerprint the Python sources and packaged resources of a managed Hub."""
from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _package_resource(relative: Path) -> bool:
    """Keep these paths aligned with setuptools package-data in pyproject.toml."""
    parts = relative.parts
    return (relative.as_posix() in {"defaults.toml", "automation_browser.js",
                                     "repo_plan/repo-plan.v1.schema.json"}
            or len(parts) == 2 and (
                parts[0] == "grammars" and relative.suffix == ".gbnf"
                or parts[0] == "data" and relative.suffix == ".json"
            )
            or len(parts) == 3 and parts[:2] == ("data", "qualified_recipes")
            and relative.suffix == ".json")


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE)


def package_source_fingerprint(package_dir: Path | None = None) -> str:
    """Hash relative names and bytes of Python files and packaged resources."""
    root = Path(package_dir) if package_dir is not None else Path(__file__).parent
    root_info = root.lstat()
    if _linked(root_info) or not stat.S_ISDIR(root_info.st_mode) or not (root / "__init__.py").is_file():
        raise ValueError("runtime package directory is unavailable or linked")
    files = []
    def fail(error: OSError) -> None:
        raise error
    for directory, dirs, names in os.walk(root, followlinks=False, onerror=fail):
        dirs[:] = sorted(name for name in dirs if name != "__pycache__")
        for name in dirs:
            if _linked((Path(directory) / name).lstat()):
                raise ValueError("linked runtime source directory")
        for name in sorted(names):
            path = Path(directory) / name
            if name.endswith(".py") or _package_resource(path.relative_to(root)):
                files.append(path)
                if len(files) > 4096:
                    raise ValueError("runtime source file count exceeds limit")
    if not files:
        raise ValueError("runtime source tree is empty")
    h = hashlib.sha256()
    total = 0
    for path in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
        before = path.lstat()
        if _linked(before) or not stat.S_ISREG(before.st_mode) or before.st_size > 8 * 1024 * 1024:
            raise ValueError("invalid runtime source file")
        total += before.st_size
        if total > 64 * 1024 * 1024:
            raise ValueError("runtime source size exceeds limit")
        with path.open("rb") as stream:
            data = stream.read(before.st_size + 1)
        after = path.lstat()
        if (_linked(after) or len(data) != before.st_size or
                (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)):
            raise ValueError("runtime source changed while fingerprinting")
        encoded_name = path.relative_to(root).as_posix().encode("utf-8")
        h.update(len(encoded_name).to_bytes(4, "big"))
        h.update(encoded_name)
        h.update(hashlib.sha256(data).digest())
    return h.hexdigest()
