"""Verified extraction of pinned llama.cpp runtime release archives."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import os
from pathlib import Path, PurePosixPath
import tempfile
from typing import Any
import zipfile

from .managed_artifact_store import ArtifactIntegrityError, ManagedArtifactStore
from .selected_pack_installer import PackMember, PortablePackError


class ManagedRuntimeArchiveError(PortablePackError):
    """Pinned runtime archives cannot provide the requested closure."""


def import_runtime_members_from_archives(
    store: ManagedArtifactStore,
    members: Sequence[PackMember],
    sources: Sequence[Mapping[str, Any]],
    *, downloads_authorized: bool = False,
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
            if downloads_authorized is True:
                archive = store.ensure_artifact(
                    filename, expected_sha256=digest, size_bytes=size, source_url=url,
                )
            else:
                archive = store.find_verified_artifact(filename, expected_sha256=digest, size_bytes=size)
                if archive is None:
                    raise ManagedRuntimeArchiveError("managed_runtime_archive_download_authorization_required")
        except Exception as exc:
            raise ManagedRuntimeArchiveError(
                f"managed_runtime_archive_prepare_failed:{type(exc).__name__}"
            ) from exc
        archive_paths.append(archive.path)

    # Keep archives open while streaming members. Never extract archive paths.
    from contextlib import ExitStack
    import tarfile

    matches = {name: [] for name in wanted}
    try:
        with ExitStack() as stack:
            for archive_path in archive_paths:
                if zipfile.is_zipfile(archive_path):
                    archive = stack.enter_context(zipfile.ZipFile(archive_path, "r"))
                    entries = archive.infolist()
                    is_zip = True
                else:
                    archive = stack.enter_context(tarfile.open(archive_path, "r:*"))
                    entries = archive
                    is_zip = False
                total_size = 0
                for index, info in enumerate(entries):
                    name = info.filename if is_zip else info.name
                    size = info.file_size if is_zip else info.size
                    total_size += size
                    if index >= 100000 or size < 0 or total_size > 32 * 1024**3:
                        raise ManagedRuntimeArchiveError("managed_runtime_archive_limits_exceeded")
                    normalized = PurePosixPath(name)
                    if (name.startswith(("/", "\\")) or "\\" in name
                            or any(part in {"", ".", ".."} for part in normalized.parts)):
                        raise ManagedRuntimeArchiveError("managed_runtime_archive_path_unsafe")
                    if info.is_dir() if is_zip else info.isdir():
                        continue
                    basename = normalized.name
                    if basename not in wanted:
                        continue
                    if is_zip:
                        mode = (info.external_attr >> 16) & 0xFFFF
                        if mode and (mode & 0o170000) not in {0, 0o100000}:
                            raise ManagedRuntimeArchiveError("managed_runtime_archive_member_not_regular")
                        if info.flag_bits & 0x1:
                            raise ManagedRuntimeArchiveError("managed_runtime_archive_member_encrypted")
                    elif not info.isfile():
                        raise ManagedRuntimeArchiveError("managed_runtime_archive_member_not_regular")
                    if size != wanted[basename].size_bytes:
                        raise ManagedRuntimeArchiveError("managed_runtime_archive_member_size_mismatch")
                    matches[basename].append((archive, info, is_zip))
            if any(not entries for entries in matches.values()):
                raise ManagedRuntimeArchiveError("managed_runtime_archive_member_missing")
            if any(len(entries) > 1 for entries in matches.values()):
                raise ManagedRuntimeArchiveError("managed_runtime_archive_member_ambiguous")

            imported: dict[str, str] = {}
            with tempfile.TemporaryDirectory(prefix="runtime-unpack-", dir=store.root) as temp_dir:
                verified_temp_paths: dict[tuple[str, int], Path] = {}
                for name, member in wanted.items():
                    archive, info, is_zip = matches[name][0]
                    source = archive.open(info, "r") if is_zip else archive.extractfile(info)
                    if source is None:
                        raise ManagedRuntimeArchiveError("managed_runtime_archive_member_not_regular")
                    identity = (member.sha256, member.size_bytes)
                    temp_path = verified_temp_paths.get(identity)
                    output = None
                    if temp_path is None:
                        temp_path = Path(temp_dir) / name
                        output = temp_path.open("xb")
                    try:
                        with source:
                            written = 0
                            hasher = hashlib.sha256()
                            while True:
                                block = source.read(min(1024 * 1024, member.size_bytes - written + 1))
                                if not block:
                                    break
                                written += len(block)
                                if written > member.size_bytes:
                                    raise ManagedRuntimeArchiveError("managed_runtime_archive_member_oversize")
                                hasher.update(block)
                                if output is not None:
                                    output.write(block)
                            if written != member.size_bytes or hasher.hexdigest() != member.sha256:
                                raise ArtifactIntegrityError("runtime_archive_member_mismatch")
                            if output is not None:
                                output.flush()
                                os.fsync(output.fileno())
                    finally:
                        if output is not None:
                            output.close()
                    verified_temp_paths[identity] = temp_path
                    stored = store.import_file(temp_path, name, expected_sha256=member.sha256,
                                               size_bytes=member.size_bytes)
                    imported[f"runtime:{name}"] = str(stored.path)
            return imported
    except ManagedRuntimeArchiveError:
        raise
    except (zipfile.BadZipFile, tarfile.TarError) as exc:
        raise ManagedRuntimeArchiveError("managed_runtime_archive_invalid") from exc
    except Exception as exc:
        raise ManagedRuntimeArchiveError(
            f"managed_runtime_archive_member_import_failed:{type(exc).__name__}"
        ) from exc
