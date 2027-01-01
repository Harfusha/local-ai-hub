import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from local_ai_hub import selected_pack_installer as install
from local_ai_hub.managed_artifact_store import ManagedArtifactStore, StoredArtifact


def _synthetic_pack(monkeypatch, data: bytes = b"verified model bytes", *, pinned_source=True, authorized=True):
    digest = hashlib.sha256(data).hexdigest()
    member = install.PackMember("model", "model.gguf", len(data), digest)
    provenance = [{
            "filename": member.name,
            "size_bytes": member.size_bytes,
            "sha256": member.sha256,
            "repository": "test/model",
            "revision": "a" * 40,
        }] if pinned_source else [{"filename": member.name, "sha256": member.sha256,
                                    "size_bytes": member.size_bytes}]
    raw = json.dumps(
        {
            "capability": {},
            "artifact_provenance": provenance,
            "external_distribution_allowed": authorized,
            "profile": {"activation_allowed": authorized, "production_qualified": authorized},
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    pack = install.PortableStockPack(
        manifest_sha256=hashlib.sha256(raw).hexdigest(),
        profile_id="synthetic-profile",
        capability_id="synthetic-capability",
        members=(member,),
        route={},
        manifest_bytes=raw,
    )
    monkeypatch.setattr(install, "_read_manifest", lambda *_args: pack)
    monkeypatch.setattr(install, "_capability_matches", lambda *_args: True)
    return raw, member


@pytest.mark.parametrize("missing", ["owner_idle", "smoke", "register", "unregister", "activate", "restore_active"])
def test_install_rejects_missing_adapters_before_preparation(tmp_path, monkeypatch, missing):
    raw, _ = _synthetic_pack(monkeypatch)
    store = ManagedArtifactStore(tmp_path / "store")
    def forbidden(*_args, **_kwargs):
        pytest.fail("artifact preparation must not start")
    monkeypatch.setattr(store, "find_verified_artifact", forbidden)
    monkeypatch.setattr(store, "ensure_artifact", forbidden)
    callbacks = {name: (lambda *_: True) for name in
                 ("owner_idle", "smoke", "register", "unregister", "activate", "restore_active")}
    callbacks[missing] = None
    with pytest.raises(install.PortablePackError, match="callback_invalid|native_smoke_adapter_required"):
        install.install_managed_stock_pack_from_store(
            raw, expected_sha256=hashlib.sha256(raw).hexdigest(), profile_id="synthetic-profile",
            actual_capability={}, artifact_store=store, model_root=str(tmp_path / "models"),
            runtime_root=str(tmp_path / "runtime"), prior_active_revision=None,
            downloads_authorized=True, **callbacks,
        )
    assert not (tmp_path / "models").exists()


def test_install_requires_download_permission_but_reuses_verified_cache(tmp_path, monkeypatch):
    from types import SimpleNamespace

    raw, member = _synthetic_pack(monkeypatch)
    store = ManagedArtifactStore(tmp_path / "store")
    args = dict(expected_sha256=hashlib.sha256(raw).hexdigest(), profile_id="synthetic-profile",
                actual_capability={}, artifact_store=store, model_root=str(tmp_path / "models"),
                runtime_root=str(tmp_path / "runtime"), prior_active_revision=None, owner_idle=lambda: True,
                register=lambda *_: {}, unregister=lambda *_: True, activate=lambda *_: "active",
                restore_active=lambda *_: True, smoke=lambda *_: {})
    downloads = []
    def download(*_args, **_kwargs):
        downloads.append(True)
        return SimpleNamespace(path=tmp_path / member.name)

    monkeypatch.setattr(store, "ensure_artifact", download)
    monkeypatch.setattr(install, "install_managed_stock_pack",
                        lambda *_args, **kwargs: kwargs["source_locations"])
    with pytest.raises(install.PortablePackError, match="install_download_authorization_required"):
        install.install_managed_stock_pack_from_store(raw, **args)
    assert not downloads
    source = tmp_path / member.name
    source.write_bytes(b"verified model bytes")
    result = install.install_managed_stock_pack_from_store(raw, **args, downloads_authorized=True)
    assert downloads == [True] and result["model:" + member.name] == str(source)
    store.import_file(str(source), member.name, expected_sha256=member.sha256, size_bytes=member.size_bytes)
    result = install.install_managed_stock_pack_from_store(raw, **args)
    assert downloads == [True] and result["model:" + member.name] != str(source)


def test_qualified_stage_only_never_activates_or_downloads_without_permission(tmp_path, monkeypatch):
    raw, member = _synthetic_pack(monkeypatch, pinned_source=True, authorized=False)
    calls = []
    monkeypatch.setattr(install, "_authorize_local_qualified_pack", lambda *a, **k: calls.append(k))
    store = ManagedArtifactStore(tmp_path / "store")
    source = tmp_path / member.name
    source.write_bytes(b"verified model bytes")
    args = dict(expected_sha256=hashlib.sha256(raw).hexdigest(), profile_id="synthetic-profile",
                actual_capability={}, artifact_store=store, model_root=str(tmp_path / "models"),
                runtime_root=str(tmp_path / "runtime"), prior_active_revision=None, owner_idle=lambda: True,
                register=None, unregister=None, activate=None, restore_active=None, stage_only=True)
    with pytest.raises(install.PortablePackError, match="staging_authorization_required"):
        install.install_managed_stock_pack_from_store(raw, **args)
    assert not calls
    with pytest.raises(install.PortablePackError, match="download_authorization_required"):
        install.install_managed_stock_pack_from_store(raw, **args, staging_authorized=True)
    assert not (tmp_path / "models").exists()
    stage = install.install_managed_stock_pack_from_store(
        raw, **args, staging_authorized=True, artifact_paths={"model:" + member.name: str(source)})
    assert isinstance(stage, install.PortableStageReceipt)
    assert Path(stage.members[0].destination).read_bytes() == source.read_bytes()
    assert all(call["staging_authorized"] is True and call["activation_authorized"] is False for call in calls)


def test_capacity_preflight_deduplicates_and_accounts_for_temporary_bytes(tmp_path, monkeypatch):
    from local_ai_hub.managed_artifact_store import ArtifactIdentityError, ArtifactStoreSpaceError
    from types import SimpleNamespace

    store = ManagedArtifactStore(tmp_path / "store")
    source = tmp_path / "source"
    source.write_bytes(b"abc")
    digest = hashlib.sha256(b"abc").hexdigest()
    store.import_file(source, "a.bin", expected_sha256=digest, size_bytes=3)
    missing = ("b.bin", "f" * 64, 10)
    assert store.preflight_capacity([("a.bin", digest, 3), missing, missing], temporary_bytes=4) == 14
    with pytest.raises(ArtifactIdentityError, match="size_conflict"):
        store.preflight_capacity([missing, ("c.bin", "f" * 64, 11)])
    monkeypatch.setattr("local_ai_hub.managed_artifact_store.shutil.disk_usage",
                        lambda _: SimpleNamespace(free=13))
    with pytest.raises(ArtifactStoreSpaceError, match="insufficient_space"):
        store.preflight_capacity([missing], temporary_bytes=4)


def test_cached_runtime_never_fetches_archive(tmp_path, monkeypatch):
    from dataclasses import replace
    from local_ai_hub import managed_runtime_archives

    raw, model = _synthetic_pack(monkeypatch, pinned_source=False)
    pack = install._read_manifest(raw)
    runtime_data = b"runtime"
    runtime = install.PackMember("runtime", "llama-server.exe", len(runtime_data),
                                 hashlib.sha256(runtime_data).hexdigest())
    monkeypatch.setattr(install, "_read_manifest", lambda *_args: replace(pack, members=(model, runtime)))
    store = ManagedArtifactStore(tmp_path / "store")
    for member, data in ((model, b"verified model bytes"), (runtime, runtime_data)):
        source = tmp_path / member.name
        source.write_bytes(data)
        store.import_file(source, member.name, expected_sha256=member.sha256, size_bytes=member.size_bytes)
    monkeypatch.setattr(managed_runtime_archives, "import_runtime_members_from_archives",
                        lambda *_: pytest.fail("unexpected archive download"))
    monkeypatch.setattr(install, "install_managed_stock_pack", lambda *_args, **kw: kw["source_locations"])
    result = install.install_managed_stock_pack_from_store(
        raw, expected_sha256=hashlib.sha256(raw).hexdigest(), profile_id="synthetic-profile",
        actual_capability={}, artifact_store=store, model_root=str(tmp_path / "models"),
        runtime_root=str(tmp_path / "runtime"), prior_active_revision=None, owner_idle=lambda: True,
        smoke=lambda *_: {"status": "passed"}, register=lambda *_: {}, unregister=lambda *_: True,
        activate=lambda *_: "active", restore_active=lambda *_: True,
    )
    assert set(result) == {"model:model.gguf", "runtime:llama-server.exe"}


def test_unqualified_pack_is_rejected_before_artifact_retrieval_or_activation(tmp_path, monkeypatch):
    raw, _member = _synthetic_pack(monkeypatch, authorized=False)
    store = ManagedArtifactStore(tmp_path / "shared-store")
    calls = []
    monkeypatch.setattr(store, "ensure_artifact", lambda *args, **kwargs: calls.append("fetch"))
    with pytest.raises(install.PortablePackError, match="managed_install_profile_not_authorized"):
        install.install_managed_stock_pack_from_store(
            raw,
            expected_sha256=hashlib.sha256(raw).hexdigest(),
            profile_id="synthetic-profile",
            actual_capability={},
            artifact_store=store,
            artifact_paths={},
            artifact_urls={},
            model_root=str(tmp_path / "models"),
            runtime_root=str(tmp_path / "runtime"),
            prior_active_revision=None,
            owner_idle=lambda: True,
            register=lambda *_: calls.append("register"),
            unregister=lambda *_: True,
            activate=lambda *_: calls.append("activate"),
            restore_active=lambda *_: True,
        )
    assert calls == []


def test_managed_install_from_store_imports_exact_pack_and_reuses_normal_transaction(tmp_path, monkeypatch):
    raw, member = _synthetic_pack(monkeypatch)
    source = tmp_path / "downloaded-model.gguf"
    source.write_bytes(b"verified model bytes")
    store = ManagedArtifactStore(tmp_path / "shared-store")
    transaction = {}
    sentinel = object()

    def install_transaction(received_raw, **kwargs):
        assert received_raw == raw
        transaction.update(kwargs)
        return sentinel

    monkeypatch.setattr(install, "install_managed_stock_pack", install_transaction)
    result = install.install_managed_stock_pack_from_store(
        raw,
        expected_sha256=hashlib.sha256(raw).hexdigest(),
        profile_id="synthetic-profile",
        actual_capability={},
        artifact_store=store,
        artifact_paths={"model:model.gguf": str(source)},
        artifact_urls={},
        model_root=str(tmp_path / "models"),
        runtime_root=str(tmp_path / "runtime"),
        prior_active_revision=None,
        owner_idle=lambda: True,
        smoke=lambda *_: {"status": "passed"},
        register=lambda *_: {},
        unregister=lambda *_: True,
        activate=lambda *_: "active",
        restore_active=lambda *_: True,
    )

    assert result is sentinel
    stored_path = transaction["source_locations"]["model:model.gguf"]
    assert stored_path == str(store.root / "names" / member.sha256 / member.name)
    assert Path(stored_path).read_bytes() == source.read_bytes()


def test_managed_install_uses_only_manifest_pinned_model_source(tmp_path, monkeypatch):
    raw, member = _synthetic_pack(monkeypatch)
    store = ManagedArtifactStore(tmp_path / "shared-store")
    fetched = []
    stored_path = store.root / "names" / member.sha256 / member.name

    def ensure(filename, **kwargs):
        fetched.append((filename, kwargs))
        return StoredArtifact(stored_path, member.sha256, member.size_bytes)

    monkeypatch.setattr(store, "ensure_artifact", ensure)
    monkeypatch.setattr(install, "install_managed_stock_pack", lambda *_args, **_kwargs: "installed")
    result = install.install_managed_stock_pack_from_store(
        raw,
        expected_sha256=hashlib.sha256(raw).hexdigest(),
        profile_id="synthetic-profile",
        actual_capability={},
        artifact_store=store,
        artifact_paths={},
        artifact_urls={},
        downloads_authorized=True,
        model_root=str(tmp_path / "models"),
        runtime_root=str(tmp_path / "runtime"),
        prior_active_revision=None,
        owner_idle=lambda: True,
        smoke=lambda *_: {"status": "passed"},
        register=lambda *_: {},
        unregister=lambda *_: True,
        activate=lambda *_: "active",
        restore_active=lambda *_: True,
    )

    assert result == "installed"
    assert fetched == [(
        "model.gguf",
        {
            "expected_sha256": member.sha256,
            "size_bytes": member.size_bytes,
            "source_url": "https://huggingface.co/test/model/resolve/" + "a" * 40 + "/model.gguf?download=true",
        },
    )]


def test_managed_install_rejects_duplicate_provenance_member(tmp_path, monkeypatch):
    raw, _ = _synthetic_pack(monkeypatch)
    manifest = json.loads(raw)
    manifest["artifact_provenance"].append(dict(manifest["artifact_provenance"][0]))
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    store = ManagedArtifactStore(tmp_path / "shared-store")
    fetches = []
    monkeypatch.setattr(store, "ensure_artifact", lambda *args, **kwargs: fetches.append(args))

    with pytest.raises(install.PortablePackError, match="managed_artifact_provenance_member_mismatch"):
        install.install_managed_stock_pack_from_store(
            raw,
            expected_sha256=hashlib.sha256(raw).hexdigest(),
            profile_id="synthetic-profile",
            actual_capability={},
            artifact_store=store,
            artifact_paths={},
            artifact_urls={},
            model_root=str(tmp_path / "models"),
            runtime_root=str(tmp_path / "runtime"),
            prior_active_revision=None,
            owner_idle=lambda: True,
            smoke=lambda *_: {"status": "passed"},
            register=lambda *_: {},
            unregister=lambda *_: True,
            activate=lambda *_: "active",
            restore_active=lambda *_: True,
        )

    assert fetches == []


@pytest.mark.parametrize(("platform", "architecture", "distribution_platform"), [
    ("windows", "x86_64", "windows-amd64"),
    ("linux", "x86_64", "linux-amd64"),
    ("macos", "aarch64", "macos-arm64"),
])
def test_managed_install_extracts_verified_runtime_closure_from_cached_release_archive(
        tmp_path, monkeypatch, platform, architecture, distribution_platform):
    model_bytes = b"verified model bytes"
    runtime_bytes = b"verified runtime bytes"
    model_digest = hashlib.sha256(model_bytes).hexdigest()
    runtime_digest = hashlib.sha256(runtime_bytes).hexdigest()
    members = (
        install.PackMember("model", "model.gguf", len(model_bytes), model_digest),
        install.PackMember("runtime", "llama-server.exe", len(runtime_bytes), runtime_digest),
    )
    manifest = {
        "capability": {},
        "external_distribution_allowed": True,
        "profile": {"activation_allowed": True, "production_qualified": True},
        "artifact_provenance": [{
            "filename": "model.gguf", "size_bytes": len(model_bytes), "sha256": model_digest,
            "repository": "test/model", "revision": "a" * 40,
        }],
    }
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    pack = install.PortableStockPack(
        manifest_sha256=hashlib.sha256(raw).hexdigest(),
        profile_id="synthetic-profile", capability_id="synthetic-capability", members=members,
        route={}, manifest_bytes=raw,
    )
    monkeypatch.setattr(install, "_read_manifest", lambda *_args: pack)
    monkeypatch.setattr(install, "_capability_matches", lambda *_args: True)

    archive_path = tmp_path / "release.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("bin/llama-server.exe", runtime_bytes)
    store = ManagedArtifactStore(tmp_path / "shared-store")
    archive_raw = archive_path.read_bytes()
    archive_sha = hashlib.sha256(archive_raw).hexdigest()
    store.import_file(archive_path, "release.zip", expected_sha256=archive_sha, size_bytes=len(archive_raw))

    class _Runtime:
        @staticmethod
        def distribution_manifest():
            return {
                "platform": distribution_platform,
                "sources": [{
                    "filename": "release.zip", "size_bytes": len(archive_raw),
                    "sha256": archive_sha, "source_url": "https://example.invalid/release.zip",
                }],
            }

    monkeypatch.setitem(install.stock.RUNTIME_MANIFESTS, "cpu", _Runtime())
    monkeypatch.setitem(install.stock.RECIPE_MANIFESTS, "synthetic-profile",
                        install.stock.RECIPE_MANIFESTS["gemma-cpu-short-4k"])
    monkeypatch.setattr(install, "portable_capability_for_profile",
                        lambda _profile: {"platform": platform, "architecture": architecture})
    monkeypatch.setattr(install.stock, "_profile", lambda _id: {"runtime": {"accelerator": "cpu"}})
    model_path = tmp_path / "model.gguf"
    model_path.write_bytes(model_bytes)
    captured = {}
    def forbidden_download(*_args, **_kwargs):
        pytest.fail("cached archive must not call the download path")
    monkeypatch.setattr(store, "ensure_artifact", forbidden_download)
    monkeypatch.setattr(
        install, "install_managed_stock_pack",
        lambda _raw, **kwargs: captured.update(kwargs) or "installed",
    )

    result = install.install_managed_stock_pack_from_store(
        raw,
        expected_sha256=hashlib.sha256(raw).hexdigest(),
        profile_id="synthetic-profile",
        actual_capability={},
        artifact_store=store,
        artifact_paths={"model:model.gguf": str(model_path)},
        artifact_urls={},
        model_root=str(tmp_path / "models"),
        runtime_root=str(tmp_path / "runtime"),
        prior_active_revision=None,
        owner_idle=lambda: True,
        smoke=lambda *_: {"status": "passed"},
        register=lambda *_: {},
        unregister=lambda *_: True,
        activate=lambda *_: "active",
        restore_active=lambda *_: True,
    )

    assert result == "installed"
    runtime_cas_path = Path(captured["source_locations"]["runtime:llama-server.exe"])
    assert runtime_cas_path.read_bytes() == runtime_bytes
    assert Path(captured["source_locations"]["model:model.gguf"]).read_bytes() == model_bytes


def test_managed_install_from_store_rejects_missing_member_source_before_transaction(tmp_path, monkeypatch):
    raw, _ = _synthetic_pack(monkeypatch, pinned_source=False)
    store = ManagedArtifactStore(tmp_path / "shared-store")

    with pytest.raises(install.PortablePackError, match="managed_artifact_source_roster_mismatch"):
        install.install_managed_stock_pack_from_store(
            raw,
            expected_sha256=hashlib.sha256(raw).hexdigest(),
            profile_id="synthetic-profile",
            actual_capability={},
            artifact_store=store,
            artifact_paths={},
            artifact_urls={},
            model_root=str(tmp_path / "models"),
            runtime_root=str(tmp_path / "runtime"),
            prior_active_revision=None,
            owner_idle=lambda: True,
            smoke=lambda *_: {"status": "passed"},
            register=lambda *_: {},
            unregister=lambda *_: True,
            activate=lambda *_: "active",
            restore_active=lambda *_: True,
        )


def test_managed_install_from_store_checks_owner_before_fetch(tmp_path, monkeypatch):
    raw, _ = _synthetic_pack(monkeypatch)
    store = ManagedArtifactStore(tmp_path / "shared-store")
    fetches = []
    monkeypatch.setattr(store, "ensure_artifact", lambda *args, **kwargs: fetches.append(args))

    with pytest.raises(install.PortablePackError, match="managed_install_owner_busy"):
        install.install_managed_stock_pack_from_store(
            raw,
            expected_sha256=hashlib.sha256(raw).hexdigest(),
            profile_id="synthetic-profile",
            actual_capability={},
            artifact_store=store,
            artifact_paths={},
            artifact_urls={
                "model:model.gguf": "https://huggingface.co/test/model/resolve/" + "a" * 40
                + "/model.gguf?download=true",
            },
            model_root=str(tmp_path / "models"),
            runtime_root=str(tmp_path / "runtime"),
            prior_active_revision=None,
            owner_idle=lambda: False,
            smoke=lambda *_: {"status": "passed"},
            register=lambda *_: {},
            unregister=lambda *_: True,
            activate=lambda *_: "active",
            restore_active=lambda *_: True,
        )

    assert fetches == []


def test_managed_install_checks_owner_before_staging(tmp_path, monkeypatch):
    stage_calls = []
    monkeypatch.setattr(install, "stage_portable_stock_pack", lambda *_args, **_kwargs: stage_calls.append(True))

    with pytest.raises(install.PortablePackError, match="managed_install_owner_busy"):
        install.install_managed_stock_pack(
            b"manifest",
            expected_sha256="0" * 64,
            profile_id="profile",
            actual_capability={},
            source_locations={},
            model_root=str(tmp_path / "models"),
            runtime_root=str(tmp_path / "runtime"),
            prior_active_revision=None,
            owner_idle=lambda: False,
            smoke=lambda *_: {"status": "passed"},
            register=lambda *_: {"model_id": "m", "runtime_id": "r", "recipe_id": "p"},
            unregister=lambda *_: True,
            activate=lambda *_: "active",
            restore_active=lambda *_: True,
        )

    assert stage_calls == []


@pytest.mark.parametrize("archive_required", [False, True])
def test_posix_staging_space_includes_private_executable_before_fetch(tmp_path, monkeypatch, archive_required):
    from types import SimpleNamespace

    digest = hashlib.sha256(b"runtime").hexdigest()
    member = install.PackMember("runtime", "llama-server", 7, digest)
    capability = {"platform": "linux", "architecture": "x86_64", "runtime_revision": "a" * 40}
    raw = json.dumps({
        "capability": capability, "external_distribution_allowed": True,
        "profile": {"activation_allowed": True, "production_qualified": True},
        "artifact_provenance": [],
    }).encode()
    pack = install.PortableStockPack("b" * 64, "test-profile", "c" * 64, (member,), {}, raw)
    monkeypatch.setattr(install, "_read_manifest", lambda *_args: pack)
    monkeypatch.setattr(install, "_capability_matches", lambda *_args: True)
    monkeypatch.setattr(install, "portable_capability_for_profile", lambda *_args: capability)
    monkeypatch.setitem(install.stock.RECIPE_MANIFESTS, "test-profile", SimpleNamespace(runtime_id="test"))
    source = {"filename": "runtime.tar.gz", "sha256": "d" * 64, "size_bytes": 20}
    runtime = SimpleNamespace(executable_sha256=digest, distribution_manifest=lambda: {
        "platform": "linux-amd64", "sources": [source],
    })
    monkeypatch.setitem(install.stock.RUNTIME_MANIFESTS, "test", runtime)
    store = ManagedArtifactStore(tmp_path / "store")
    checks = []

    def preflight(identities, *, temporary_bytes):
        checks.append((identities, temporary_bytes))
        raise RuntimeError("stop before fetch")

    monkeypatch.setattr(store, "preflight_capacity", preflight)
    with pytest.raises(RuntimeError, match="stop before fetch"):
        install.install_managed_stock_pack_from_store(
            raw, expected_sha256=hashlib.sha256(raw).hexdigest(), profile_id="test-profile",
            actual_capability=capability, artifact_store=store,
            artifact_paths={} if archive_required else {"runtime:llama-server": "unused"},
            downloads_authorized=True,
            model_root=str(tmp_path / "models"), runtime_root=str(tmp_path / "runtime"),
            prior_active_revision=None, owner_idle=lambda: True, smoke=lambda *_: {},
            register=lambda *_: {}, unregister=lambda *_: True, activate=lambda *_: "active",
            restore_active=lambda *_: True,
        )
    assert len(checks) == 1
    assert checks[0][1] == (14 if archive_required else 7)
