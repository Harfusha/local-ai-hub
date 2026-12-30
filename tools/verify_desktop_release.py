"""Validate exact CI-built desktop archives and stage them for release publication."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import tempfile
from pathlib import Path
import plistlib
from pathlib import PurePosixPath
import re
import shutil
import stat
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.install_desktop import verify_archive
from tools.desktop_sbom import RUST_TARGETS, verify_sbom

TARGETS = (("Linux", "X64"), ("Windows", "X64"), ("macOS", "ARM64"), ("macOS", "X64"))
_RELEASE_TAG = re.compile(
    r"^v([0-9]+\.[0-9]+\.[0-9]+)(?:-qa\.[0-9]+)?$"
)


def release_version(tag: str) -> str:
    """Return bundle version from the stable or QA tag grammar in release.yml."""
    if not isinstance(tag, str):
        raise ValueError("Expected stable or QA vMAJOR.MINOR.PATCH release tag")
    match = _RELEASE_TAG.fullmatch(tag)
    if match is None:
        raise ValueError("Expected stable or QA vMAJOR.MINOR.PATCH release tag")
    return match.group(1)


_MAX_PORTABLE_ARCHIVE = 64 * 1024 * 1024


def _read_stage_archive(path: Path, limit: int = _MAX_PORTABLE_ARCHIVE) -> tuple[bytes, os.stat_result]:
    # Bound one descriptor read to its observed size, also during growth.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or not 0 <= before.st_size <= limit:
            raise ValueError(f"Missing, duplicate or oversized CI desktop asset: {path.name}")
        raw = stream.read(before.st_size + 1)
        after = os.fstat(stream.fileno())
        if (len(raw) != before.st_size
                or (after.st_dev, after.st_ino, after.st_mode, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                != (before.st_dev, before.st_ino, before.st_mode, before.st_size, before.st_mtime_ns, before.st_ctime_ns)):
            raise ValueError(f"CI desktop asset changed while reading: {path.name}")
    return raw, before


def _write_admitted_archive(source: Path, destination: Path, raw: bytes, source_stat: os.stat_result) -> None:
    if source.absolute() == destination.absolute():
        raise shutil.SameFileError(f"{source!r} and {destination!r} are the same file")
    try:
        existing = destination.stat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(existing.st_mode):
            raise shutil.SpecialFileError(f"Non-regular desktop asset destination: {destination}")
        try:
            same_current = source.samefile(destination)
        except FileNotFoundError:
            same_current = False
        if same_current or os.path.samestat(source_stat, existing):
            raise shutil.SameFileError(f"{source!r} and {destination!r} are the same file")
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(destination, flags, 0o666), "wb") as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode):
            raise shutil.SpecialFileError(f"Non-regular desktop asset destination: {destination}")
        try:
            current_source = source.stat()
        except FileNotFoundError:
            current_source = None
        if (os.path.samestat(source_stat, opened)
                or (current_source is not None and os.path.samestat(current_source, opened))):
            raise shutil.SameFileError(f"{source!r} and {destination!r} are the same file")
        stream.truncate(0)
        if stream.write(raw) != len(raw):
            raise OSError("Incomplete desktop archive staging write")


def _stage_into(source: Path, destination: Path, version: str, revision: str) -> None:
    for system, arch in TARGETS:
        name = f"local-ai-hub-desktop-{system}-{arch}.zip"
        matches = list(source.rglob(name))
        if len(matches) != 1:
            raise ValueError(f"Missing, duplicate or oversized CI desktop asset: {name}")
        archive_bytes, archive_stat = _read_stage_archive(matches[0])
        receipt, _binary = verify_archive(archive_bytes, version=version, revision=revision, system=system, arch=arch)
        if receipt["format"] != 2:
            raise ValueError(f"New desktop release requires license and lock evidence: {name}")
        _write_admitted_archive(matches[0], destination / name, archive_bytes, archive_stat)
        del archive_bytes
        sbom_name = f"local-ai-hub-desktop-{system}-{arch}.sbom.cdx.json"
        sboms = list(source.rglob(sbom_name))
        if len(sboms) != 1 or sboms[0].stat().st_size > 32 * 1024 * 1024:
            raise ValueError(f"Missing, duplicate or oversized desktop SBOM: {sbom_name}")
        staged_sbom = destination / sbom_name
        sbom_bytes, _ = _read_stage_archive(sboms[0], 32 * 1024 * 1024)
        staged_sbom.write_bytes(sbom_bytes)
        del sbom_bytes
        verify_sbom(staged_sbom, binary=_binary, cargo_lock=ROOT / "desktop" / "Cargo.lock",
                    revision=revision, target=RUST_TARGETS[(system, arch)])
        if system == "Windows":
            attestation_name = f"local-ai-hub-desktop-{system}-{arch}.authenticode.json"
            attestations = list(source.rglob(attestation_name))
            if len(attestations) != 1:
                raise ValueError(f"Missing or duplicate Windows Authenticode evidence: {attestation_name}")
            if attestations[0].stat().st_size > 8192:
                raise ValueError(f"Oversized Windows Authenticode evidence: {attestation_name}")
            staged_attestation = destination / attestation_name
            attestation_bytes, _ = _read_stage_archive(attestations[0], 8192)
            staged_attestation.write_bytes(attestation_bytes)
            if staged_attestation.stat().st_size > 8192:
                raise ValueError(f"Oversized Windows Authenticode evidence: {attestation_name}")
            evidence = json.loads(staged_attestation.read_text(encoding="utf-8-sig"))
            _verify_windows_attestation(evidence, _binary)
        if system == "macOS":
            app_name = f"local-ai-hub-desktop-{system}-{arch}.app.zip"
            app_files = list(source.rglob(app_name))
            if len(app_files) != 1 or app_files[0].stat().st_size > 64 * 1024 * 1024:
                raise ValueError(f"Missing, duplicate or oversized notarized macOS app: {app_name}")
            staged_app = destination / app_name
            app_bytes, _ = _read_stage_archive(app_files[0], _MAX_PORTABLE_ARCHIVE)
            staged_app.write_bytes(app_bytes)
            del app_bytes
            _verify_mac_app(staged_app, version=version, binary=_binary)


def stage(source: Path, destination: Path, version: str, revision: str) -> None:
    """Validate all assets before publishing any, without replacing existing files."""
    destination = destination.absolute()
    if (not destination.is_dir() or any(
        path.is_symlink() or getattr(path, "is_junction", lambda: False)()
        for path in (destination, *destination.parents)
    )):
        raise ValueError("Desktop release destination must be an unlinked directory")
    if destination.resolve().is_relative_to(source.resolve()):
        raise ValueError("Desktop release destination cannot be inside the source")
    with tempfile.TemporaryDirectory(prefix=".desktop-stage-", dir=destination) as temporary:
        staging = Path(temporary)
        _stage_into(source, staging, version, revision)
        assets = sorted(staging.iterdir())
        for asset in assets:
            if os.path.lexists(destination / asset.name):
                raise ValueError(f"Desktop release destination already contains {asset.name}")
        published: list[tuple[Path, Path]] = []
        try:
            for asset in assets:
                target = destination / asset.name
                # A hard link publishes a complete file and refuses concurrent replacements.
                os.link(asset, target)
                published.append((asset, target))
        except BaseException as exc:
            for asset, target in reversed(published):
                try:
                    if target.exists() and target.samefile(asset):
                        target.unlink()
                except OSError as cleanup_error:
                    exc.add_note(f"Could not remove published asset {target}: {cleanup_error}")
            raise


def _verify_windows_attestation(evidence: object, binary: bytes) -> None:
    if (not isinstance(evidence, dict) or type(evidence.get("format")) is not int
            or evidence.get("format") != 1 or evidence.get("status") != "Valid"
            or not isinstance(evidence.get("signer"), str) or not evidence["signer"]
            or not isinstance(evidence.get("thumbprint"), str)
            or not re.fullmatch(r"[0-9A-Fa-f]{40}", evidence["thumbprint"])
            or evidence.get("sha256") != hashlib.sha256(binary).hexdigest()):
        raise ValueError("Windows Authenticode evidence is missing or not bound to the release binary")


def _verify_mac_app(path: Path | bytes, *, version: str, binary: bytes) -> None:
    executable = "Local AI Hub.app/Contents/MacOS/local-ai-hub-desktop"
    required = {executable, "Local AI Hub.app/Contents/Info.plist",
                "Local AI Hub.app/Contents/_CodeSignature/CodeResources", "notarization-receipt.json"}
    source = io.BytesIO(path) if isinstance(path, bytes) else path
    with zipfile.ZipFile(source) as archive:
        infos = archive.infolist()
        entries = [item.filename for item in infos]
        if (len(entries) > 4096 or len(entries) != len(set(entries))
                or sum(item.file_size for item in infos) > 64 * 1024 * 1024):
            raise ValueError("Oversized macOS app archive")
        if (any(name.startswith("/") or "\\" in name or ".." in PurePosixPath(name).parts
                or (stat.S_IFMT(item.external_attr >> 16) == stat.S_IFLNK)
                or not (name == "notarization-receipt.json" or name == "Local AI Hub.app"
                        or name.startswith("Local AI Hub.app/"))
                for name, item in zip(entries, infos)) or not required.issubset(entries)):
            raise ValueError("Incomplete or unsafe macOS app archive")
        sizes = {item.filename: item.file_size for item in infos}
        if (sizes["Local AI Hub.app/Contents/Info.plist"] > 1024 * 1024
                or sizes["notarization-receipt.json"] > 8192
                or sizes["Local AI Hub.app/Contents/_CodeSignature/CodeResources"] == 0):
            raise ValueError("Invalid macOS signature or notarization evidence size")
        plist = plistlib.loads(archive.read("Local AI Hub.app/Contents/Info.plist"))
        receipt = json.loads(archive.read("notarization-receipt.json"))
        if (plist.get("CFBundleIdentifier") != "com.harfusha.local-ai-hub"
                or plist.get("CFBundleExecutable") != "local-ai-hub-desktop"
                or plist.get("CFBundleShortVersionString") != version):
            raise ValueError("macOS app identity or version mismatch")
        if archive.read(executable) != binary:
            raise ValueError("macOS app binary differs from the portable release binary")
        submitted_sha = receipt.get("submitted_zip_sha256") if isinstance(receipt, dict) else None
        if (not isinstance(receipt, dict) or type(receipt.get("format")) is not int
                or receipt.get("format") != 1 or receipt.get("status") != "Accepted"
                or not isinstance(receipt.get("submission_id"), str) or not receipt["submission_id"]
                or not isinstance(receipt.get("team_id"), str)
                or not re.fullmatch(r"[A-Z0-9]{10}", receipt["team_id"])
                or receipt.get("binary_sha256") != hashlib.sha256(binary).hexdigest()
                or not isinstance(submitted_sha, str) or len(submitted_sha) != 64
                or any(c not in "0123456789abcdef" for c in submitted_sha)):
            raise ValueError("macOS notarization receipt is missing or invalid")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    stage(args.source, args.destination, args.version, args.revision)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
