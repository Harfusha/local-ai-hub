from __future__ import annotations

from io import BytesIO
import hashlib
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request

import pytest

from local_ai_hub import managed_artifact_store as store_module
from local_ai_hub.managed_artifact_store import (
    ArtifactIdentityError,
    ArtifactIntegrityError,
    ArtifactSourceRequired,
    ArtifactStoreSpaceError,
    ManagedArtifactStore,
)


def _identity(data: bytes) -> tuple[str, int]:
    return hashlib.sha256(data).hexdigest(), len(data)


def test_import_file_verifies_and_returns_filename_alias(tmp_path: Path) -> None:
    data = b"verified local runtime bytes"
    source = tmp_path / "downloaded-source.bin"
    source.write_bytes(data)
    digest, size = _identity(data)

    result = ManagedArtifactStore(tmp_path / "shared-store").import_file(
        source, "llama-server.exe", expected_sha256=digest, size_bytes=size
    )

    assert result.path.name == "llama-server.exe"
    assert result.path.read_bytes() == data
    assert result.sha256 == digest
    assert result.size_bytes == size
    assert result.path.samefile(tmp_path / "shared-store" / "sha256" / digest)


def test_different_names_for_same_hash_share_one_blob(tmp_path: Path) -> None:
    data = b"shared immutable model bytes"
    source = tmp_path / "source.bin"
    source.write_bytes(data)
    digest, size = _identity(data)
    store = ManagedArtifactStore(tmp_path / "store")

    first = store.import_file(source, "model-a.gguf", expected_sha256=digest, size_bytes=size)
    second = store.import_file(source, "model-b.gguf", expected_sha256=digest, size_bytes=size)

    assert first.path != second.path
    assert first.path.samefile(second.path)
    assert len(list((tmp_path / "store" / "sha256").iterdir())) == 1


def test_import_rejects_hash_or_size_mismatch_without_publishing(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"not the declared bytes")
    store = ManagedArtifactStore(tmp_path / "store")

    with pytest.raises(ArtifactIntegrityError, match="artifact_source_mismatch"):
        store.import_file(source, "model.gguf", expected_sha256="0" * 64, size_bytes=5)

    assert not list((tmp_path / "store").rglob("*.partial"))
    assert not list((tmp_path / "store" / "sha256").glob("*"))


def test_existing_verified_artifact_is_reused_without_source_url(tmp_path: Path, monkeypatch) -> None:
    data = b"already installed model bytes"
    source = tmp_path / "source.bin"
    source.write_bytes(data)
    digest, size = _identity(data)
    store = ManagedArtifactStore(tmp_path / "store")
    initial = store.import_file(source, "weights.gguf", expected_sha256=digest, size_bytes=size)

    def forbidden(*args, **kwargs):
        raise AssertionError("cache hit must not fetch")

    monkeypatch.setattr(store_module, "_open_https", forbidden)
    cached = store.ensure_artifact("weights.gguf", expected_sha256=digest, size_bytes=size)

    assert cached == initial


def test_ensure_artifact_fetches_https_source_only_when_missing(tmp_path: Path, monkeypatch) -> None:
    data = b"streamed pinned artifact"
    digest, size = _identity(data)
    seen = []

    def fake_open(request, timeout):
        seen.append((request.full_url, timeout))
        return BytesIO(data)

    monkeypatch.setattr(store_module, "_open_https", fake_open)
    result = ManagedArtifactStore(tmp_path / "store").ensure_artifact(
        "model.gguf", expected_sha256=digest, size_bytes=size,
        source_url="https://huggingface.co/example/model/resolve/0123456789abcdef/model.gguf",
        timeout_seconds=9,
    )

    assert result.path.read_bytes() == data
    assert seen == [("https://huggingface.co/example/model/resolve/0123456789abcdef/model.gguf", 9)]
    assert not list((tmp_path / "store").glob("*.partial"))


def test_download_hash_failure_removes_partial(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(store_module, "_open_https", lambda *a, **k: BytesIO(b"wrong bytes"))
    store = ManagedArtifactStore(tmp_path / "store")

    with pytest.raises(ArtifactIntegrityError, match="artifact_download_mismatch"):
        store.ensure_artifact(
            "model.gguf", expected_sha256=hashlib.sha256(b"right bytes").hexdigest(),
            size_bytes=len(b"right bytes"), source_url="https://example.test/model.gguf",
        )

    assert not list((tmp_path / "store").rglob("*.partial"))
    assert not list((tmp_path / "store" / "sha256").glob("*"))


def test_corrupt_cached_blob_is_rejected(tmp_path: Path) -> None:
    data = b"original bytes"
    source = tmp_path / "source.bin"
    source.write_bytes(data)
    digest, size = _identity(data)
    store = ManagedArtifactStore(tmp_path / "store")
    result = store.import_file(source, "model.gguf", expected_sha256=digest, size_bytes=size)
    result.path.write_bytes(b"tampered bytes")

    with pytest.raises(ArtifactIntegrityError, match="artifact_store_entry_corrupt"):
        store.ensure_artifact("model.gguf", expected_sha256=digest, size_bytes=size)


def test_insufficient_space_fails_before_network_request(tmp_path: Path, monkeypatch) -> None:
    data = b"one-megabyte-placeholder"
    digest, size = _identity(data)
    monkeypatch.setattr(store_module.shutil, "disk_usage", lambda path: SimpleNamespace(free=size - 1))
    monkeypatch.setattr(store_module, "_open_https", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network must not start")))

    with pytest.raises(ArtifactStoreSpaceError, match="artifact_store_insufficient_space"):
        ManagedArtifactStore(tmp_path / "store").ensure_artifact(
            "model.gguf", expected_sha256=digest, size_bytes=size,
            source_url="https://example.test/model.gguf",
        )


@pytest.mark.parametrize("url", [
    "http://example.test/model.gguf",
    "https://user:secret@example.test/model.gguf",
    "https://example.test/model.gguf#fragment",
])
def test_unsafe_source_urls_are_rejected(tmp_path: Path, url: str) -> None:
    data = b"artifact"
    digest, size = _identity(data)

    with pytest.raises(ArtifactIdentityError):
        ManagedArtifactStore(tmp_path / "store").ensure_artifact(
            "model.gguf", expected_sha256=digest, size_bytes=size, source_url=url
        )


def test_missing_source_is_reported_without_network(tmp_path: Path) -> None:
    data = b"artifact"
    digest, size = _identity(data)

    with pytest.raises(ArtifactSourceRequired, match="artifact_source_required"):
        ManagedArtifactStore(tmp_path / "store").ensure_artifact(
            "model.gguf", expected_sha256=digest, size_bytes=size
        )


def test_redirect_policy_rejects_http_downgrade_but_allows_https_cdn() -> None:
    handler = store_module._HttpsOnlyRedirectHandler()
    request = Request("https://huggingface.co/example/model.gguf")

    with pytest.raises(ArtifactIdentityError, match="artifact_source_url_unsafe"):
        handler.redirect_request(
            request, BytesIO(), 302, "Found", {}, "http://storage.example/model.gguf"
        )

    redirected = handler.redirect_request(
        request, BytesIO(), 302, "Found", {}, "https://cdn.example/model.gguf"
    )
    assert redirected is not None
    assert redirected.full_url == "https://cdn.example/model.gguf"


@pytest.mark.parametrize("filename", ["../model.gguf", "dir/model.gguf", "dir\\model.gguf", "", ".."])
def test_filename_must_be_single_component(tmp_path: Path, filename: str) -> None:
    data = b"artifact"
    digest, size = _identity(data)

    with pytest.raises(ArtifactIdentityError, match="artifact_filename_invalid"):
        ManagedArtifactStore(tmp_path / "store").ensure_artifact(
            filename, expected_sha256=digest, size_bytes=size,
            source_url="https://example.test/model.gguf",
        )
