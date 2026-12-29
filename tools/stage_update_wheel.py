"""Offline wheel staging only. Never activates or modifies an installation."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath


def regular_unlinked(path: Path) -> bool:
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except OSError:
            return False
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            return False
    return path.is_file()


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage(wheel: Path, destination: Path, expected_sha256: str) -> Path:
    """Create a new staging directory. Existing paths are never replaced."""
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("expected lowercase SHA-256")
    if not wheel.is_absolute() or not destination.is_absolute():
        raise ValueError("absolute paths required")
    if not regular_unlinked(wheel) or wheel.suffix != ".whl":
        raise ValueError("regular unlinked wheel required")
    if destination.exists() or destination.is_symlink():
        raise ValueError("destination already exists")
    parent = destination.parent
    if not parent.is_dir() or any(
        p.is_symlink() or getattr(p.lstat(), "st_file_attributes", 0) & 0x400
        for p in (parent, *parent.parents)
    ):
        raise ValueError("unlinked existing destination parent required")
    if digest(wheel) != expected_sha256:
        raise ValueError("wheel digest mismatch")
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        if len({n.casefold() for n in names}) != len(names):
            raise ValueError("duplicate wheel members")
        for entry in archive.infolist():
            name = entry.filename
            parts = PurePosixPath(name).parts
            if (not parts or name.startswith("/") or "\\" in name or ":" in name
                    or ".." in parts or stat.S_ISLNK(entry.external_attr >> 16)):
                raise ValueError("unsafe wheel member")
        metadata = [n for n in names if n.endswith(".dist-info/METADATA")]
        if len(metadata) != 1 or archive.getinfo(metadata[0]).file_size > 65536:
            raise ValueError("invalid wheel metadata")
        headers = archive.read(metadata[0]).decode("utf-8").splitlines()
        names_header = [h[6:].strip() for h in headers if h.startswith("Name: ")]
        if len(names_header) != 1 or re.sub(r"[-_.]+", "-", names_header[0]).lower() != "local-ai-hub":
            raise ValueError("unexpected distribution")
    destination.mkdir()
    copied = destination / wheel.name
    manifest = destination / "stage.json"
    created = []
    try:
        with wheel.open("rb") as src, copied.open("xb") as dst:
            created.append(copied)
            import shutil
            shutil.copyfileobj(src, dst)
        if digest(copied) != expected_sha256:
            raise ValueError("staged digest mismatch")
        with manifest.open("x", encoding="utf-8") as out:
            created.append(manifest)
            json.dump({"wheel": wheel.name, "sha256": expected_sha256, "activation": False}, out)
            out.write("\n")
        return manifest
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        try:
            destination.rmdir()
        except OSError:
            pass
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    print(stage(args.wheel, args.destination, args.sha256))


if __name__ == "__main__":
    main()
