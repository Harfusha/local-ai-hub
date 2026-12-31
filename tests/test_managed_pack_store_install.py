import hashlib
import json
from pathlib import Path

import pytest

from local_ai_hub import selected_pack_installer as install
from local_ai_hub.managed_artifact_store import ManagedArtifactStore, StoredArtifact


def _synthetic_pack(monkeypatch, data: bytes = b"verified model bytes", *, pinned_source=True):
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
        {"capability": {}, "artifact_provenance": provenance},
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
