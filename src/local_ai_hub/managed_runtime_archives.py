"""Verified extraction of pinned llama.cpp runtime release archives."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import os
from pathlib import Path, PurePosixPath
import tempfile
from typing import Any
import zipfile

from .managed_artifact_store import ManagedArtifactStore
from .selected_pack_installer import PackMember, PortablePackError


class ManagedRuntimeArchiveError(PortablePackError):
    """Pinned runtime archives cannot provide the requested closure."""


def import_runtime_members_from_archives(
    store: ManagedArtifactStore,
    members: Sequence[PackMember],
    sources: Sequence[Mapping[str, Any]],
) -> dict[str, str]:
    """Fetch pinned source archives lazily and import only exact runtime members.

    ZIP entries are never extracted by path. Basenames are matched to the
    manifest closure, streamed into a temporary file under the CAS volume, and
    imported only after ``ManagedArtifactStore`` verifies exact size and SHA.
    """
    if not isinstance(store, ManagedArtifactStore):
        raise ManagedRuntimeArchiveError("managed_runtime_archive_store_invalid")
    requested = [member for member in members if member.kind == "runtime"]
    if not requested:
        return {}
    wanted = {member.name: member for member in requested}
    if len(wanted) != len(requested):
        raise ManagedRuntimeArchiveError("managed_runtime_member_names_ambiguous")
    if not isinstance(sources, Sequence) or isinstance(sources, (str, bytes)) or not sources:
        raise ManagedRuntimeArchiveError("managed_runtime_sources_unavailable")

    archive_paths: list[Path] = []
    for source in sources:
        if not isinstance(source, Mapping):
            raise ManagedRuntimeArchiveError("managed_runtime_source_invalid")
        filename = source.get("filename")
        digest = source.get("sha256")
        size = source.get("size_bytes")
        url = source.get("source_url")
        try:
            archive = store.ensure_artifact(
                filename, expected_sha256=digest, size_bytes=size, source_url=url,
            )
        except Exception as exc:
            raise ManagedRuntimeArchiveError(
                f"managed_runtime_archive_prepare_failed:{type(exc).__name__}"
            ) from exc
        archive_paths.append(archive.path)

    matches: dict[str, list[tuple[Path, zipfile.ZipInfo]]] = {name: [] for name in wanted}
    try:
        for archive_path in archive_paths:
            with zipfile.ZipFile(archive_path, "r") as archive:
                for info in archive.infolist():
                    normalized = PurePosixPath(info.filename)
                    if (info.filename.startswith(("/", "\\")) or "\\" in info.filename
                            or any(part in {"", ".", ".."} for part in normalized.parts)):
                        raise ManagedRuntimeArchiveError("managed_runtime_archive_path_unsafe")
                    if info.is_dir():
                        continue
                    basename = normalized.name
                    if basename not in wanted:
                        continue
                    mode = (info.external_attr >> 16) & 0xFFFF
                    if mode and (mode & 0o170000) not in {0, 0o100000}:
                        raise ManagedRuntimeArchiveError("managed_runtime_archive_member_not_regular")
                    if info.flag_bits & 0x1:
                        raise ManagedRuntimeArchiveError("managed_runtime_archive_member_encrypted")
                    if info.file_size != wanted[basename].size_bytes:
                        raise ManagedRuntimeArchiveError("managed_runtime_archive_member_size_mismatch")
                    matches[basename].append((archive_path, info))
    except zipfile.BadZipFile as exc:
        raise ManagedRuntimeArchiveError("managed_runtime_archive_invalid") from exc

    missing = sorted(name for name, entries in matches.items() if not entries)
    ambiguous = sorted(name for name, entries in matches.items() if len(entries) > 1)
    if missing:
        raise ManagedRuntimeArchiveError("managed_runtime_archive_member_missing")
    if ambiguous:
        raise ManagedRuntimeArchiveError("managed_runtime_archive_member_ambiguous")

    imported: dict[str, str] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="runtime-unpack-", dir=store.root) as temp_dir:
            temp_root = Path(temp_dir)
            for name, ((archive_path, info), member) in (
                (name, (matches[name][0], wanted[name])) for name in wanted
            ):
                temp_path = temp_root / name
                with zipfile.ZipFile(archive_path, "r") as archive, archive.open(info, "r") as source:
                    written = 0
                    with temp_path.open("xb") as output:
                        while True:
                            block = source.read(min(1024 * 1024, member.size_bytes - written + 1))
                            if not block:
                                break
                            written += len(block)
                            if written > member.size_bytes:
                                raise ManagedRuntimeArchiveError("managed_runtime_archive_member_oversize")
                            output.write(block)
                        output.flush()
                        os.fsync(output.fileno())
                stored = store.import_file(
                    temp_path, name,
                    expected_sha256=member.sha256,
                    size_bytes=member.size_bytes,
                )
                imported[f"runtime:{name}"] = str(stored.path)
    except ManagedRuntimeArchiveError:
        raise
    except Exception as exc:
        raise ManagedRuntimeArchiveError(
            f"managed_runtime_archive_member_import_failed:{type(exc).__name__}"
        ) from exc
    return imported
