import hashlib
from pathlib import Path
import zipfile

import pytest

from local_ai_hub.managed_artifact_store import ManagedArtifactStore
from local_ai_hub.managed_runtime_archives import (
    ManagedRuntimeArchiveError,
    import_runtime_members_from_archives,
)
from local_ai_hub.selected_pack_installer import PackMember


def _archive(tmp_path: Path, entries: dict[str, bytes]) -> Path:
    path = tmp_path / "runtime.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return path


def _member(name: str, data: bytes) -> PackMember:
    return PackMember("runtime", name, len(data), hashlib.sha256(data).hexdigest())


def _source(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    return {
        "filename": "runtime.zip",
        "size_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "source_url": "https://example.invalid/runtime.zip",
    }


def _cached_store(tmp_path: Path, archive: Path) -> ManagedArtifactStore:
    store = ManagedArtifactStore(tmp_path / "cas")
    source = _source(archive)
    cached = store.import_file(
        archive, source["filename"], expected_sha256=source["sha256"], size_bytes=source["size_bytes"],
    )
    store.ensure_artifact = lambda *_args, **_kwargs: cached
    return store


def test_same_content_runtime_members_reuse_one_verified_temp_payload(tmp_path, monkeypatch):
    first, second, distinct = b"shared runtime bytes", b"shared runtime bytes", b"other runtime bytes"
    archive_path = _archive(tmp_path, {
        "bin/first.dll": first,
        "bin/second.dll": second,
        "bin/other.dll": distinct,
    })
    store = _cached_store(tmp_path, archive_path)
    source_paths = []
    original_import = store.import_file

    def record_import(source, filename, *, expected_sha256, size_bytes):
        source_paths.append(Path(source))
        return original_import(
            source, filename, expected_sha256=expected_sha256, size_bytes=size_bytes,
        )

    monkeypatch.setattr(store, "import_file", record_import)
    result = import_runtime_members_from_archives(
        store,
        [_member("first.dll", first), _member("second.dll", second), _member("other.dll", distinct)],
        [_source(archive_path)],
    )

    assert source_paths[0] == source_paths[1]
    assert source_paths[2] != source_paths[0]
    assert Path(result["runtime:first.dll"]).samefile(Path(result["runtime:second.dll"]))
    assert not Path(result["runtime:first.dll"]).samefile(Path(result["runtime:other.dll"]))


def test_same_digest_members_still_verify_every_archive_stream(tmp_path):
    expected, changed = b"same bytes", b"fake bytes"
    archive_path = _archive(tmp_path, {
        "bin/first.dll": expected,
        "bin/second.dll": changed,
    })
    store = _cached_store(tmp_path, archive_path)
    member = _member("first.dll", expected)

    with pytest.raises(ManagedRuntimeArchiveError, match="member_import_failed:ArtifactIntegrityError"):
        import_runtime_members_from_archives(
            store, [member, _member("second.dll", expected)], [_source(archive_path)],
        )


def test_imports_only_exact_runtime_members_from_pinned_archives(tmp_path):
    server, runtime = b"server closure", b"cuda runtime"
    archive_path = _archive(tmp_path, {
        "llama-b13584/bin/llama-server.exe": server,
        "llama-b13584/bin/cudart64_13.dll": runtime,
        "ignored.txt": b"not imported",
    })
    store = _cached_store(tmp_path, archive_path)
    source = _source(archive_path)

    result = import_runtime_members_from_archives(
        store, [_member("llama-server.exe", server), _member("cudart64_13.dll", runtime)], [source],
    )

    assert set(result) == {"runtime:llama-server.exe", "runtime:cudart64_13.dll"}
    assert Path(result["runtime:llama-server.exe"]).read_bytes() == server
    assert Path(result["runtime:cudart64_13.dll"]).read_bytes() == runtime
    assert not (store.root / "names" / hashlib.sha256(b"not imported").hexdigest() / "ignored.txt").exists()


@pytest.mark.parametrize("entries, error", [
    ({"../llama-server.exe": b"server closure"}, "managed_runtime_archive_path_unsafe"),
    ({"llama-server.exe": b"wrong"}, "managed_runtime_archive_member_size_mismatch"),
    ({"other.dll": b"ignored"}, "managed_runtime_archive_member_missing"),
    ({"x/llama-server.exe": b"server closure", "y/llama-server.exe": b"server closure"},
     "managed_runtime_archive_member_ambiguous"),
])
def test_rejects_archive_entries_that_do_not_prove_exact_runtime_closure(tmp_path, entries, error):
    server = b"server closure"
    archive_path = _archive(tmp_path, entries)
    store = _cached_store(tmp_path, archive_path)

    with pytest.raises(ManagedRuntimeArchiveError, match=error):
        import_runtime_members_from_archives(store, [_member("llama-server.exe", server)], [_source(archive_path)])


def test_member_digest_mismatch_fails_cas_import(tmp_path):
    server = b"server closure"
    archive_path = _archive(tmp_path, {"llama-server.exe": server})
    store = _cached_store(tmp_path, archive_path)
    bad = PackMember("runtime", "llama-server.exe", len(server), "0" * 64)

    with pytest.raises(ManagedRuntimeArchiveError, match="member_import_failed:ArtifactIntegrityError"):
        import_runtime_members_from_archives(store, [bad], [_source(archive_path)])

@pytest.mark.parametrize("kind", ["regular", "traversal", "symlink", "duplicate", "bad_hash"])
def test_tar_runtime_closure_is_verified_without_path_extraction(tmp_path, kind):
    import io
    import tarfile

    payload = b"native executable"
    archive_path = tmp_path / "runtime.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        info = tarfile.TarInfo("../llama-server" if kind == "traversal" else "bin/llama-server")
        if kind == "symlink":
            info.type = tarfile.SYMTYPE
            info.linkname = "/outside"
            archive.addfile(info)
        else:
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
            if kind == "duplicate":
                archive.addfile(info, io.BytesIO(payload))
    store = _cached_store(tmp_path, archive_path)
    member = _member("llama-server", payload)
    if kind == "bad_hash":
        member = PackMember("runtime", member.name, member.size_bytes, "0" * 64)
    if kind == "regular":
        result = import_runtime_members_from_archives(store, [member], [_source(archive_path)])
        assert Path(result["runtime:llama-server"]).read_bytes() == payload
    else:
        errors = {"traversal": "path_unsafe", "symlink": "member_not_regular",
                  "duplicate": "member_ambiguous", "bad_hash": "ArtifactIntegrityError"}
        with pytest.raises(ManagedRuntimeArchiveError, match=errors[kind]):
            import_runtime_members_from_archives(store, [member], [_source(archive_path)])
    assert not (tmp_path / "llama-server").exists()

@pytest.mark.parametrize("archive_bytes", [b"server closure", b"wrong! closure"])
def test_cached_member_still_requires_exact_archive_bytes(tmp_path, archive_bytes):
    expected = b"server closure"
    assert len(archive_bytes) == len(expected)
    archive_path = _archive(tmp_path, {"llama-server.exe": archive_bytes})
    store = _cached_store(tmp_path, archive_path)
    member = _member("llama-server.exe", expected)
    local = tmp_path / "cached-member.exe"
    local.write_bytes(expected)
    cached = store.import_file(local, member.name, expected_sha256=member.sha256,
                               size_bytes=member.size_bytes)
    if archive_bytes == expected:
        result = import_runtime_members_from_archives(store, [member], [_source(archive_path)])
        assert Path(result["runtime:llama-server.exe"]) == cached.path
    else:
        with pytest.raises(ManagedRuntimeArchiveError, match="member_import_failed:ArtifactIntegrityError"):
            import_runtime_members_from_archives(store, [member], [_source(archive_path)])
    assert cached.path.read_bytes() == expected
