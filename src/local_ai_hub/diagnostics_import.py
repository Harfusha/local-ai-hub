"""Inspect or unpack a support archive without modifying live Hub state."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import getpass
import json
import os
import re
import stat
from pathlib import Path, PurePosixPath
from typing import Any

from .diagnostics_export import DEFAULT_MAX_ARCHIVE_BYTES, DEFAULT_MAX_SOURCE_BYTES, _opened_file_path

MAX_ARCHIVE_MEMBERS = 100_000


def _identity(path: Path) -> tuple[int, int]:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        raise ValueError("Linked import paths are not permitted")
    return info.st_dev, info.st_ino


def _cleanup_owned(owned: dict[Path, tuple[int, int]], root: Path) -> None:
    """Remove only entries created by this import, preserving foreign changes."""
    for path in sorted(owned, key=lambda p: len(p.parts), reverse=True):
        try:
            parent = path.parent
            while path != root and parent != root.parent:
                if parent not in owned or _identity(parent) != owned[parent]:
                    raise ValueError("Import directory changed")
                if parent == root:
                    break
                parent = parent.parent
            if _identity(path) != owned[path]:
                continue
            if path.is_dir():
                path.rmdir()
            else:
                path.unlink()
        except (OSError, ValueError):
            # Never recursively remove a replaced or externally populated path.
            continue


def _member_path(name: str) -> PurePosixPath:
    parts = name.split("/")
    reserved = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", re.I)
    if any(not p or p in {".", ".."} or p.endswith((" ", ".")) or
           re.search(r'[\\:*?"<>|\x00-\x1f]', p) or reserved.match(p) for p in parts):
        raise ValueError(f"Unsafe archive member: {name!r}")
    return PurePosixPath(*parts)


def inspect_archive(archive_path: Path, password: str, *, destination: Path | None = None,
                    max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES,
                    max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES) -> dict[str, Any]:
    """Verify every member. Optional import requires a new directory."""
    import pyzipper

    # Freeze the requested pathname without following links.
    if destination is not None:
        destination = Path(os.path.abspath(destination))
    owned: dict[Path, tuple[int, int]] = {}
    try:
        with ExitStack() as stack:
            # Opening a FIFO for reading can block before fstat can reject it.
            flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
            stream = stack.enter_context(os.fdopen(os.open(archive_path, flags), "rb"))
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Archive must be a regular file")
            if info.st_size > max_archive_bytes:
                raise ValueError("Archive exceeds configured size limit")
            archive = stack.enter_context(pyzipper.AESZipFile(stream))
            archive.setpassword(password.encode("utf-8"))
            members = archive.infolist()
            if len(members) > MAX_ARCHIVE_MEMBERS:
                raise ValueError("Archive member count exceeds limit")
            names: set[str] = set()
            declared = 0
            for member in members:
                _member_path(member.filename)
                key = member.filename.casefold()
                if key in names or member.is_dir() or stat.S_ISLNK(member.external_attr >> 16):
                    raise ValueError("Duplicate or non-file archive member")
                if not member.flag_bits & 1:
                    raise ValueError("Unencrypted archive member")
                if getattr(member, "wz_aes_strength", None) != 3:
                    raise ValueError("Support archive requires AES-256 encryption")
                names.add(key)
                declared += member.file_size
            if declared > max_source_bytes:
                raise ValueError("Expanded archive exceeds configured size limit")
            if "manifest.json" not in names:
                raise ValueError("Missing support manifest")
            info = archive.getinfo("manifest.json")
            if info.file_size > 16 * 1024 * 1024:
                raise ValueError("Support manifest exceeds size limit")
            manifest = json.loads(archive.read(info))
            if not isinstance(manifest, dict) or manifest.get("format") != "local-ai-hub-support" or manifest.get("version") != 2:
                raise ValueError("Unsupported support archive")
            entries = manifest.get("files")
            if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
                raise ValueError("Invalid support manifest files")
            included = [entry for entry in entries if entry.get("status") == "included"]
            if any(not isinstance(entry.get("name"), str) or type(entry.get("bytes")) is not int
                   or entry["bytes"] < 0 for entry in included):
                raise ValueError("Invalid support manifest file entry")
            listed = {entry["name"]: entry["bytes"] for entry in included}
            if len(listed) != len(included):
                raise ValueError("Duplicate support manifest file entry")
            actual = {member.filename: member.file_size for member in members
                      if member.filename not in {"manifest.json", "README.txt"}}
            if listed != actual:
                raise ValueError("Support manifest does not match archive members")
            if destination is not None:
                # Check the entire existing parent chain before creating the
                # import root. A regular leaf can still be reached via a link.
                for parent in reversed(destination.absolute().parents):
                    _identity(parent)
                destination.mkdir(exist_ok=False)
                owned[destination] = _identity(destination)
            total = 0
            for member in members:
                target = destination.joinpath(*_member_path(member.filename).parts) if destination else None
                if target:
                    parent = destination
                    for part in target.relative_to(destination).parts[:-1]:
                        if _identity(parent) != owned[parent]:
                            raise ValueError("Import directory changed")
                        parent = parent / part
                        if parent not in owned:
                            parent.mkdir()
                            owned[parent] = _identity(parent)
                        elif _identity(parent) != owned[parent]:
                            raise ValueError("Import directory changed")
                    if _identity(parent) != owned[parent]:
                        raise ValueError("Import directory changed")
                with archive.open(member) as source:
                    output = target.open("xb") if target else None
                    try:
                        if target:
                            # Bind cleanup ownership to the file we actually opened.
                            # The pathname may have been replaced after open().
                            opened = os.fstat(output.fileno())
                            opened_identity = (opened.st_dev, opened.st_ino)
                            # The pathname can still be redirected after the
                            # parent check. Verify the actual opened handle
                            # before writing any archive bytes or claiming it.
                            actual = _opened_file_path(output)
                            parent = target.parent
                            while True:
                                if _identity(parent) != owned[parent]:
                                    raise ValueError("Import directory changed")
                                if parent == destination:
                                    break
                                parent = parent.parent
                            if (not stat.S_ISREG(opened.st_mode) or not actual.is_absolute()
                                    or os.path.normcase(os.path.normpath(str(actual))) != os.path.normcase(os.path.normpath(str(target)))
                                    or _identity(target) != opened_identity):
                                raise ValueError("Import file changed after opening")
                            owned[target] = opened_identity
                        while chunk := source.read(64 * 1024):
                            total += len(chunk)
                            if total > max_source_bytes:
                                raise ValueError("Expanded archive exceeds configured size limit")
                            if output:
                                output.write(chunk)
                    finally:
                        if output:
                            output.close()
            return {"format": manifest["format"], "version": manifest["version"],
                    "scope": manifest.get("scope"), "files_verified": len(members),
                    "bytes_verified": total, "categories": sorted({str(e.get("category"))
                        for e in manifest.get("files", []) if isinstance(e, dict)})}
    except BaseException as exc:
        if owned and destination is not None:
            _cleanup_owned(owned, destination)
            if destination.exists():
                exc.add_note(f"Import cleanup retained changed or externally populated directory: {destination}")
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify a Local AI Hub support ZIP offline")
    parser.add_argument("archive", type=Path)
    parser.add_argument("--import-to", type=Path, help="Unpack into a new directory")
    args = parser.parse_args()
    report = inspect_archive(args.archive, getpass.getpass("Archive password: "), destination=args.import_to)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
