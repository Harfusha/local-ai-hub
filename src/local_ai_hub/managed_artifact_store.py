"""Verified content-addressed storage for managed model/runtime artifacts.

Callers supply immutable source URLs and expected artifact identities. This
module never chooses a repository or constructs a download URL.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import BinaryIO
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CHUNK_BYTES = 1024 * 1024
_MAX_TIMEOUT_SECONDS = 120


class _HttpsOnlyRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ManagedArtifactStore._validate_source_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_https(request: Request, *, timeout: int):
    return build_opener(_HttpsOnlyRedirectHandler()).open(request, timeout=timeout)


class ManagedArtifactStoreError(RuntimeError):
    """Base error for managed artifact storage failures."""


class ArtifactIdentityError(ManagedArtifactStoreError):
    """Artifact name, size, or digest declaration is invalid."""


class ArtifactIntegrityError(ManagedArtifactStoreError):
    """Bytes do not match their declared size and SHA-256."""


class ArtifactSourceRequired(ManagedArtifactStoreError):
    """No verified local bytes or approved source URL is available."""


class ArtifactStoreSpaceError(ManagedArtifactStoreError):
    """Store volume cannot hold the complete artifact."""


@dataclass(frozen=True, slots=True)
class StoredArtifact:
    """Verified path usable by a staging transaction."""

    path: Path
    sha256: str
    size_bytes: int


class ManagedArtifactStore:
    """Content-addressed store with hard-linked filename aliases.

    The explicit root should be the installation's shared artifact volume.
    Immutable blobs use ``sha256/<digest>``. Name aliases under
    ``names/<digest>/<filename>`` are hard links to those blobs, so two
    manifests referencing identical bytes do not create duplicate weights.
    """

    def __init__(self, root: str | Path):
        if not isinstance(root, (str, Path)) or not str(root).strip() or "\x00" in str(root):
            raise ArtifactIdentityError("artifact_store_root_invalid")
        path = Path(root)
        if not path.is_absolute():
            raise ArtifactIdentityError("artifact_store_root_must_be_absolute")
        if path.exists() and (path.is_symlink() or not path.is_dir()):
            raise ArtifactIdentityError("artifact_store_root_invalid")
        path.mkdir(parents=True, exist_ok=True)
        self.root = path.resolve()

    @staticmethod
    def _identity(filename: str, expected_sha256: str, size_bytes: int) -> tuple[str, int]:
        if (type(filename) is not str or not filename or filename in {".", ".."}
                or "\x00" in filename or Path(filename).name != filename
                or "/" in filename or "\\" in filename):
            raise ArtifactIdentityError("artifact_filename_invalid")
        if type(expected_sha256) is not str or _SHA256.fullmatch(expected_sha256) is None:
            raise ArtifactIdentityError("artifact_sha256_invalid")
        if type(size_bytes) is not int or size_bytes < 0:
            raise ArtifactIdentityError("artifact_size_invalid")
        return expected_sha256, size_bytes

    @staticmethod
    def _validate_source_url(source_url: str) -> str:
        if type(source_url) is not str or not source_url or "\x00" in source_url:
            raise ArtifactIdentityError("artifact_source_url_invalid")
        try:
            parsed = urlsplit(source_url)
            # Accessing port also validates malformed port numbers.
            _ = parsed.port
        except ValueError as exc:
            raise ArtifactIdentityError("artifact_source_url_invalid") from exc
        if (parsed.scheme.lower() != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.fragment):
            raise ArtifactIdentityError("artifact_source_url_unsafe")
        return source_url

    def _blob_path(self, digest: str) -> Path:
        return self.root / "sha256" / digest

    def _alias_path(self, digest: str, filename: str) -> Path:
        return self.root / "names" / digest / filename

    @staticmethod
    def _hash_file(path: Path) -> tuple[str, int]:
        hasher = hashlib.sha256()
        size = 0
        with path.open("rb") as stream:
            while True:
                block = stream.read(_CHUNK_BYTES)
                if not block:
                    break
                size += len(block)
                hasher.update(block)
        return hasher.hexdigest(), size

    def _verified_existing(self, path: Path, digest: str, size_bytes: int) -> bool:
        if not path.exists():
            return False
        if path.is_symlink() or not path.is_file():
            raise ArtifactIntegrityError("artifact_store_entry_invalid")
        actual_digest, actual_size = self._hash_file(path)
        if actual_digest != digest or actual_size != size_bytes:
            raise ArtifactIntegrityError("artifact_store_entry_corrupt")
        return True

    def _ensure_alias(self, digest: str, filename: str, size_bytes: int) -> Path:
        blob = self._blob_path(digest)
        alias = self._alias_path(digest, filename)
        names_root = self.root / "names"
        names_root.mkdir(parents=True, exist_ok=True)
        if names_root.is_symlink() or not names_root.is_dir():
            raise ArtifactIntegrityError("artifact_store_alias_directory_invalid")
        alias.parent.mkdir(parents=True, exist_ok=True)
        if alias.parent.is_symlink() or not alias.parent.is_dir():
            raise ArtifactIntegrityError("artifact_store_alias_directory_invalid")
        if self._verified_existing(alias, digest, size_bytes):
            return alias
        try:
            os.link(blob, alias)
        except FileExistsError:
            if not self._verified_existing(alias, digest, size_bytes):
                raise ArtifactIntegrityError("artifact_store_alias_race")
        except OSError as exc:
            raise ManagedArtifactStoreError("artifact_store_hardlink_unavailable") from exc
        return alias

    def _check_existing(self, filename: str, digest: str, size_bytes: int) -> StoredArtifact | None:
        blob = self._blob_path(digest)
        if not self._verified_existing(blob, digest, size_bytes):
            return None
        alias = self._ensure_alias(digest, filename, size_bytes)
        return StoredArtifact(alias, digest, size_bytes)

    def find_verified_artifact(self, filename: str, *, expected_sha256: str, size_bytes: int) -> StoredArtifact | None:
        """Return verified cached bytes, without downloading or importing."""
        digest, size = self._identity(filename, expected_sha256, size_bytes)
        return self._check_existing(filename, digest, size)

    def preflight_capacity(self, identities: list[tuple[str, str, int]], *, temporary_bytes: int = 0) -> int:
        """Check aggregate missing CAS bytes plus bounded temporary workspace."""
        if type(temporary_bytes) is not int or temporary_bytes < 0:
            raise ArtifactIdentityError("artifact_temporary_size_invalid")
        sizes: dict[str, int] = {}
        for filename, digest, size in identities:
            self._identity(filename, digest, size)
            if digest in sizes and sizes[digest] != size:
                raise ArtifactIdentityError("artifact_size_conflict")
            sizes[digest] = size
        missing = 0
        for digest, size in sizes.items():
            blob = self._blob_path(digest)
            if blob.parent.is_symlink() or blob.is_symlink():
                raise ArtifactIntegrityError("artifact_store_entry_invalid")
            if blob.exists():
                if not blob.is_file() or blob.stat().st_size != size:
                    raise ArtifactIntegrityError("artifact_store_entry_corrupt")
            else:
                missing += size
        required = missing + temporary_bytes
        self._preflight_space(required)
        return required

    def _preflight_space(self, size_bytes: int) -> None:
        try:
            free = shutil.disk_usage(self.root).free
        except OSError as exc:
            raise ArtifactStoreSpaceError("artifact_store_space_unavailable") from exc
        if free < size_bytes:
            raise ArtifactStoreSpaceError("artifact_store_insufficient_space")

    def import_file(
        self,
        source: str | Path,
        filename: str,
        *,
        expected_sha256: str,
        size_bytes: int,
    ) -> StoredArtifact:
        """Verify local source and atomically add it to the shared CAS."""
        digest, expected_size = self._identity(filename, expected_sha256, size_bytes)
        cached = self._check_existing(filename, digest, expected_size)
        if cached is not None:
            return cached
        if not isinstance(source, (str, Path)) or not str(source).strip() or "\x00" in str(source):
            raise ArtifactIdentityError("artifact_source_path_invalid")
        source_path = Path(source)
        if not source_path.is_absolute() or source_path.is_symlink() or not source_path.is_file():
            raise ArtifactIdentityError("artifact_source_path_invalid")
        self._preflight_space(expected_size)
        actual_digest, actual_size = self._hash_file(source_path)
        if actual_digest != digest or actual_size != expected_size:
            raise ArtifactIntegrityError("artifact_source_mismatch")
        return self._publish_verified(source_path, filename, digest, expected_size)

    def ensure_artifact(
        self,
        filename: str,
        *,
        expected_sha256: str,
        size_bytes: int,
        source_url: str | None = None,
        timeout_seconds: int = 30,
    ) -> StoredArtifact:
        """Return verified cached bytes or lazily fetch from a pinned HTTPS URL."""
        digest, expected_size = self._identity(filename, expected_sha256, size_bytes)
        cached = self._check_existing(filename, digest, expected_size)
        if cached is not None:
            return cached
        if source_url is None:
            raise ArtifactSourceRequired("artifact_source_required")
        source_url = self._validate_source_url(source_url)
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= _MAX_TIMEOUT_SECONDS:
            raise ArtifactIdentityError("artifact_timeout_invalid")
        self._preflight_space(expected_size)
        temp_path: Path | None = None
        try:
            blob = self._blob_path(digest)
            blob.parent.mkdir(parents=True, exist_ok=True)
            if blob.parent.is_symlink() or not blob.parent.is_dir():
                raise ArtifactIntegrityError("artifact_store_blob_directory_invalid")
            with tempfile.NamedTemporaryFile(
                mode="w+b", prefix=".download-", suffix=".partial", dir=blob.parent, delete=False
            ) as output:
                temp_path = Path(output.name)
                request = Request(source_url, headers={"User-Agent": "LocalAIHub-artifact-store/1"})
                with _open_https(request, timeout=timeout_seconds) as response:
                    final_url = getattr(response, "geturl", lambda: source_url)()
                    self._validate_source_url(final_url)
                    self._stream_verified(response, output, digest, expected_size)
                output.flush()
                os.fsync(output.fileno())
            return self._publish_temp(temp_path, filename, digest, expected_size)
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    @staticmethod
    def _stream_verified(response: BinaryIO, output: BinaryIO, digest: str, expected_size: int) -> None:
        hasher = hashlib.sha256()
        received = 0
        while True:
            block = response.read(min(_CHUNK_BYTES, expected_size - received + 1))
            if not block:
                break
            received += len(block)
            if received > expected_size:
                raise ArtifactIntegrityError("artifact_download_oversize")
            hasher.update(block)
            output.write(block)
        if received != expected_size or hasher.hexdigest() != digest:
            raise ArtifactIntegrityError("artifact_download_mismatch")

    def _publish_verified(
        self, source_path: Path, filename: str, digest: str, size_bytes: int
    ) -> StoredArtifact:
        blob = self._blob_path(digest)
        blob.parent.mkdir(parents=True, exist_ok=True)
        if blob.parent.is_symlink() or not blob.parent.is_dir():
            raise ArtifactIntegrityError("artifact_store_blob_directory_invalid")
        if self._verified_existing(blob, digest, size_bytes):
            alias = self._ensure_alias(digest, filename, size_bytes)
            return StoredArtifact(alias, digest, size_bytes)
        temp_copy: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w+b", prefix=".publish-", suffix=".partial", dir=blob.parent, delete=False
            ) as output:
                temp_copy = Path(output.name)
                with source_path.open("rb") as source:
                    copied = 0
                    hasher = hashlib.sha256()
                    while True:
                        block = source.read(_CHUNK_BYTES)
                        if not block:
                            break
                        copied += len(block)
                        if copied > size_bytes:
                            raise ArtifactIntegrityError("artifact_source_oversize")
                        output.write(block)
                        hasher.update(block)
                    if copied != size_bytes or hasher.hexdigest() != digest:
                        raise ArtifactIntegrityError("artifact_source_mismatch")
                output.flush()
                os.fsync(output.fileno())
            return self._publish_temp(temp_copy, filename, digest, size_bytes)
        finally:
            if temp_copy is not None:
                try:
                    temp_copy.unlink(missing_ok=True)
                except OSError:
                    pass

    def _publish_temp(
        self, temp_path: Path, filename: str, digest: str, size_bytes: int
    ) -> StoredArtifact:
        blob = self._blob_path(digest)
        try:
            os.link(temp_path, blob)
        except FileExistsError:
            if not self._verified_existing(blob, digest, size_bytes):
                raise ArtifactIntegrityError("artifact_store_publish_race")
        except OSError as exc:
            raise ManagedArtifactStoreError("artifact_store_hardlink_unavailable") from exc
        alias = self._ensure_alias(digest, filename, size_bytes)
        return StoredArtifact(alias, digest, size_bytes)
