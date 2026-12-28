from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import trained_models


_LAYA_MODEL = "Harfusha/local-ai-hub-laya-run-expanded"
_REVISION = "e39264852ac9ba7c243ce33a0faa08eb647e54d4"


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _snapshot_downloader(monkeypatch: pytest.MonkeyPatch, snapshot: Path, calls: list[dict]):
    def snapshot_download(**kwargs):
        calls.append(kwargs)
        return str(snapshot)

    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(snapshot_download=snapshot_download),
    )


@pytest.mark.parametrize("revision", ["", "main", "a" * 39, "A" * 40])
def test_download_rejects_unpinned_or_malformed_revision_before_fetch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, revision: str,
):
    calls: list[dict] = []
    _snapshot_downloader(monkeypatch, tmp_path, calls)

    with pytest.raises(ValueError, match="pinned"):
        trained_models.download_trained_model(
            _LAYA_MODEL, revision, {"model.safetensors": "0" * 64}
        )

    assert calls == []


@pytest.mark.parametrize(
    "manifest",
    [
        {},
        {"model.safetensors": "bad"},
        {"../outside.bin": "0" * 64},
        {"/absolute.bin": "0" * 64},
        {r"C:\outside.bin": "0" * 64},
        {r"\\server\share\outside.bin": "0" * 64},
    ],
)
def test_download_rejects_absent_or_unsafe_hash_manifest_before_fetch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, manifest: dict[str, str],
):
    calls: list[dict] = []
    _snapshot_downloader(monkeypatch, tmp_path, calls)

    expected_error = "artifact hashes are required" if not manifest else "hash manifest"
    with pytest.raises(ValueError, match=expected_error):
        trained_models.download_trained_model(_LAYA_MODEL, _REVISION, manifest)

    assert calls == []


@pytest.mark.parametrize("allow_download,local_only", [(False, True), (True, True)])
def test_download_uses_exact_pin_and_verifies_file_hash(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    allow_download: bool,
    local_only: bool,
):
    content = b"small deterministic checkpoint fixture"
    checkpoint = tmp_path / "snapshot"
    checkpoint.mkdir()
    (checkpoint / "model.safetensors").write_bytes(content)
    calls: list[dict] = []
    _snapshot_downloader(monkeypatch, checkpoint, calls)

    result = trained_models.download_trained_model(
        _LAYA_MODEL,
        _REVISION,
        {"model.safetensors": _digest(content)},
        allow_download=allow_download,
    )

    assert result == checkpoint
    assert calls == [
        {
            "repo_id": _LAYA_MODEL,
            "revision": _REVISION,
            "allow_patterns": trained_models.TRAINED_MODEL_FILES[_LAYA_MODEL],
            "local_files_only": local_only,
        }
    ]


@pytest.mark.parametrize("file_state", ["missing", "mismatch"])
def test_download_rejects_missing_or_mismatched_checkpoint_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, file_state: str,
):
    checkpoint = tmp_path / "snapshot"
    checkpoint.mkdir()
    if file_state == "mismatch":
        (checkpoint / "model.safetensors").write_bytes(b"not the pinned bytes")
    calls: list[dict] = []
    _snapshot_downloader(monkeypatch, checkpoint, calls)

    expected_error = FileNotFoundError if file_state == "missing" else ValueError
    with pytest.raises(expected_error):
        trained_models.download_trained_model(
            _LAYA_MODEL,
            _REVISION,
            {"model.safetensors": _digest(b"expected bytes")},
        )

    assert len(calls) == 1


def test_laya_hugging_face_configuration_rejects_moving_revision():
    source, missing = trained_models.laya_checkpoint_configuration(
        {"hf_repo_id": _LAYA_MODEL, "hf_revision": "main", "hf_sha256": {}}
    )

    assert source == "hf"
    assert missing == ("hf_revision",)


def test_laya_hash_manifest_must_cover_weights_and_tokenizer():
    source, missing = trained_models.laya_checkpoint_configuration(
        {
            "hf_repo_id": _LAYA_MODEL,
            "hf_revision": _REVISION,
            "hf_sha256": {"model.safetensors": "0" * 64},
        }
    )

    assert source == "hf"
    assert missing == ("hf_sha256",)


def test_local_laya_checkpoint_needs_no_manual_hash_or_revision(tmp_path):
    checkpoint = tmp_path / "local-snapshot"
    (checkpoint / "tokenizer").mkdir(parents=True)
    for name in ("rl_agent_config.json", "model.safetensors", "tokenizer/tokenizer.json"):
        (checkpoint / name).write_bytes(name.encode())
    config = {"checkpoint_path": str(checkpoint)}
    assert trained_models.laya_checkpoint_configuration(config) == ("local", ())
    path, revision, hashes = trained_models.resolve_laya_checkpoint(config, {})
    assert (path, revision) == (str(checkpoint), checkpoint.name)
    assert hashes == {
        name: _digest(name.encode())
        for name in ("rl_agent_config.json", "model.safetensors", "tokenizer/tokenizer.json")
    }
    (checkpoint / "model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        trained_models.verify_hash_manifest(checkpoint, hashes)


def test_local_laya_checkpoint_rejects_incomplete_or_invalid_explicit_identity(tmp_path):
    checkpoint = tmp_path / "local-snapshot"
    checkpoint.mkdir()
    config = {"checkpoint_path": str(checkpoint)}
    with pytest.raises(FileNotFoundError, match="incomplete"):
        trained_models.resolve_laya_checkpoint(config, {})
    source, missing = trained_models.laya_checkpoint_configuration({
        **config, "revision": "different", "expected_sha256": {"model.safetensors": "0" * 64},
    })
    assert source == "local"
    assert set(missing) == {"revision", "expected_sha256"}


def test_local_laya_identity_is_observed_once_per_host(tmp_path, monkeypatch):
    import threading
    from types import SimpleNamespace

    from local_ai_hub.app_laya_runtime import AppLayaRuntimeMixin

    checkpoint = tmp_path / "snapshot"
    (checkpoint / "tokenizer").mkdir(parents=True)
    for name in ("rl_agent_config.json", "model.safetensors", "tokenizer/tokenizer.json"):
        (checkpoint / name).write_bytes(name.encode())
    calls = []
    original = trained_models.resolve_laya_checkpoint

    def resolve(*args):
        calls.append(True)
        return original(*args)

    monkeypatch.setattr(trained_models, "resolve_laya_checkpoint", resolve)
    host = SimpleNamespace(config={}, _laya_runtime_adapter_lock=threading.Lock())
    config = {"checkpoint_path": str(checkpoint)}
    first = AppLayaRuntimeMixin._resolve_laya_request_checkpoint(host, config)
    first[2].clear()
    second = AppLayaRuntimeMixin._resolve_laya_request_checkpoint(host, config)
    assert len(calls) == 1
    assert "model.safetensors" in second[2]
    (checkpoint / "model.safetensors").write_bytes(b"changed after observation")
    _, _, cached_hashes = AppLayaRuntimeMixin._resolve_laya_request_checkpoint(host, config)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        trained_models.verify_hash_manifest(checkpoint, cached_hashes)
    assert len(calls) == 1


def test_hf_laya_resolution_is_reused_until_configuration_changes(tmp_path, monkeypatch):
    import threading
    from types import SimpleNamespace

    from local_ai_hub.app_laya_runtime import AppLayaRuntimeMixin

    calls = []

    def resolve(config, models):
        calls.append((config["hf_revision"], models["allow_laya_downloads"]))
        return str(tmp_path), config["hf_revision"], {"model.safetensors": "a" * 64}

    monkeypatch.setattr(trained_models, "resolve_laya_checkpoint", resolve)
    host = SimpleNamespace(config={"models": {}}, _laya_runtime_adapter_lock=threading.Lock())
    config = {"hf_repo_id": _LAYA_MODEL, "hf_revision": _REVISION, "hf_sha256": {}}
    for _ in range(2):
        AppLayaRuntimeMixin._resolve_laya_request_checkpoint(host, config)
    AppLayaRuntimeMixin._resolve_laya_request_checkpoint(host, {**config, "hf_revision": "b" * 40})
    host.config["models"]["allow_laya_downloads"] = True
    AppLayaRuntimeMixin._resolve_laya_request_checkpoint(host, config)
    assert calls == [(_REVISION, False), ("b" * 40, False), (_REVISION, True)]


def test_laya_resolution_requires_independent_download_opt_in(tmp_path, monkeypatch):
    import threading
    from types import SimpleNamespace

    from local_ai_hub.app_laya_runtime import AppLayaRuntimeMixin

    calls = []

    def resolve(config, models):
        calls.append(models["allow_laya_downloads"])
        return str(tmp_path), config["hf_revision"], {"model.safetensors": "a" * 64}

    monkeypatch.setattr(trained_models, "resolve_laya_checkpoint", resolve)
    host = SimpleNamespace(
        config={"models": {"allow_hf_downloads": True}},
        _laya_runtime_adapter_lock=threading.Lock(),
    )
    config = {"hf_repo_id": _LAYA_MODEL, "hf_revision": _REVISION, "hf_sha256": {}}

    AppLayaRuntimeMixin._resolve_laya_request_checkpoint(host, config)
    host.config["models"]["allow_laya_downloads"] = False
    AppLayaRuntimeMixin._resolve_laya_request_checkpoint(host, config)
    host.config["models"] = {}
    default_config = {**config, "hf_revision": "b" * 40}
    AppLayaRuntimeMixin._resolve_laya_request_checkpoint(host, default_config)
    host.config["models"]["allow_laya_downloads"] = True
    AppLayaRuntimeMixin._resolve_laya_request_checkpoint(host, config)

    # Shared HF consent does not authorize Laya; the unchanged false policy is cached.
    assert calls == [False, False, True]


def test_resolve_laya_checkpoint_passes_configured_pin_hashes_and_download_opt_in(
    monkeypatch: pytest.MonkeyPatch,
):
    hashes = {
        "model.safetensors": "0" * 64,
        "tokenizer/tokenizer.json": "1" * 64,
    }
    calls: list[tuple[str, str, dict[str, str], bool]] = []
    checkpoint = Path("C:/model-cache/laya")

    def resolve(repo_id: str, revision: str, expected_sha256: dict[str, str], *, allow_download: bool):
        calls.append((repo_id, revision, expected_sha256, allow_download))
        return checkpoint

    monkeypatch.setattr(trained_models, "download_trained_model", resolve)

    result = trained_models.resolve_laya_checkpoint(
        {"hf_repo_id": _LAYA_MODEL, "hf_revision": _REVISION, "hf_sha256": hashes},
        {"allow_laya_downloads": True},
    )

    assert result == (str(checkpoint), _REVISION, hashes)
    assert calls == [(_LAYA_MODEL, _REVISION, hashes, True)]



@pytest.mark.parametrize("embedding", [True, False])
def test_pinned_bge_runtime_prefers_complete_verified_cache(tmp_path, monkeypatch, embedding):
    repo = ("Harfusha/local-ai-hub-bge-small-en-v1-5-code" if embedding
            else "BAAI/bge-reranker-v2-m3")
    calls = []

    def snapshot_download(**options):
        calls.append(options["local_files_only"])
        return str(tmp_path)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))
    weight = tmp_path / "model.safetensors"
    weight.write_bytes(b"weights")
    for filename in ("config.json", "modules.json", "tokenizer.json", "tokenizer_config.json",
                     "config_sentence_transformers.json", "sentence_bert_config.json"):
        (tmp_path / filename).write_text("{}")
    if not embedding:
        for filename in ("sentencepiece.bpe.model", "special_tokens_map.json"):
            (tmp_path / filename).write_text("{}")
        (tmp_path / "modules.json").unlink()  # Stock BGE has no modules bundle.
    if embedding:
        (tmp_path / "1_Pooling").mkdir()
        (tmp_path / "1_Pooling/config.json").write_text("{}")

    def resolve():
        return trained_models.resolve_runtime_trained_model(
            repo, _REVISION, _digest(b"weights"), allow_download=True,
        )

    assert resolve() == tmp_path
    assert calls == [True]
    calls.clear()
    weight.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        resolve()
    assert calls == [True]
    calls.clear()
    weight.write_bytes(b"weights")
    (tmp_path / "tokenizer.json").unlink()
    with pytest.raises(FileNotFoundError, match="tokenizer.json"):
        resolve()
    assert calls == [True, False]


def test_pinned_runtime_rechecks_local_bytes_on_reload(tmp_path, monkeypatch):
    import hashlib
    import os
    import huggingface_hub

    model = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
    weight = tmp_path / "model.safetensors"
    weight.write_bytes(b"original")
    expected = hashlib.sha256(weight.read_bytes()).hexdigest()
    before = weight.stat()
    monkeypatch.setattr(huggingface_hub, "snapshot_download", lambda **kwargs: str(tmp_path))
    assert trained_models.resolve_runtime_trained_model(model, "a" * 40, expected) == tmp_path
    weight.write_bytes(b"modified")
    os.utime(weight, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        trained_models.resolve_runtime_trained_model(model, "a" * 40, expected)


def test_stock_reranker_requires_complete_native_cache_without_download(tmp_path, monkeypatch):
    calls = []

    def snapshot_download(**options):
        calls.append(options["local_files_only"])
        return str(tmp_path)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))
    (tmp_path / "model.safetensors").write_bytes(b"stock weights")
    for filename in ("config.json", "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json"):
        (tmp_path / filename).write_text("{}")
    repo = "BAAI/bge-reranker-v2-m3"
    with pytest.raises(FileNotFoundError, match="sentencepiece.bpe.model"):
        trained_models.resolve_runtime_trained_model(repo, _REVISION, _digest(b"stock weights"), allow_download=False)
    assert calls == [True]
    (tmp_path / "sentencepiece.bpe.model").write_bytes(b"tokenizer")
    assert trained_models.resolve_runtime_trained_model(repo, _REVISION, _digest(b"stock weights"), allow_download=False) == tmp_path
    assert calls == [True, True]  # No modules.json is necessary for stock BGE.

@pytest.mark.parametrize("allow_download",[False,True])
def test_local_missing_can_acquire_once_only_with_opt_in(tmp_path,monkeypatch,allow_download):
    model=_LAYA_MODEL; expected={"model.safetensors":_digest(b"external fixture")}
    calls=[]
    def snapshot_download(**kwargs):
        calls.append(kwargs)
        if kwargs["local_files_only"]:
            raise FileNotFoundError("local missing")
        (tmp_path/"model.safetensors").write_bytes(b"external fixture")
        return str(tmp_path)
    monkeypatch.setitem(sys.modules,"huggingface_hub",SimpleNamespace(snapshot_download=snapshot_download))
    if allow_download:
        assert trained_models.download_trained_model(model,_REVISION,expected,allow_download=True)==tmp_path
        assert [x["local_files_only"] for x in calls]==[True,False]
    else:
        with pytest.raises(FileNotFoundError):
            trained_models.download_trained_model(model,_REVISION,expected,allow_download=False)
        assert [x["local_files_only"] for x in calls]==[True]
    assert all(x["revision"]==_REVISION for x in calls)


@pytest.mark.parametrize("kind",["corrupt","permission"])
def test_local_first_does_not_mask_nonmissing_errors(tmp_path,monkeypatch,kind):
    expected={"model.safetensors":_digest(b"expected")}
    (tmp_path/"model.safetensors").write_bytes(b"corrupt")
    calls=[]
    def snapshot_download(**kwargs):
        calls.append(kwargs)
        if kind=="permission":
            raise PermissionError("local permission denied")
        return str(tmp_path)
    monkeypatch.setitem(sys.modules,"huggingface_hub",SimpleNamespace(snapshot_download=snapshot_download))
    with pytest.raises(PermissionError if kind=="permission" else ValueError):
        trained_models.download_trained_model(_LAYA_MODEL,_REVISION,expected,allow_download=True)
    assert [x["local_files_only"] for x in calls]==[True]


def test_local_first_runtime_missing_tokenizer_acquires_once(tmp_path,monkeypatch):
    repo="BAAI/bge-reranker-v2-m3";payload=b"exact synthetic weight";digest=_digest(payload)
    (tmp_path/"model.safetensors").write_bytes(payload)
    required=("config.json","tokenizer.json","tokenizer_config.json","sentencepiece.bpe.model","special_tokens_map.json")
    calls=[]
    def snapshot_download(**kwargs):
        calls.append(kwargs)
        if not kwargs["local_files_only"]:
            for name in required:(tmp_path/name).write_bytes(b"synthetic")
        return str(tmp_path)
    monkeypatch.setitem(sys.modules,"huggingface_hub",SimpleNamespace(snapshot_download=snapshot_download))
    assert trained_models.resolve_runtime_trained_model(repo,_REVISION,digest,allow_download=True)==tmp_path
    assert [x["local_files_only"] for x in calls]==[True,False]
    calls.clear()
    assert trained_models.resolve_runtime_trained_model(repo,_REVISION,digest,allow_download=True)==tmp_path
    assert [x["local_files_only"] for x in calls]==[True]

def test_local_runtime_corrupt_weight_and_missing_tokenizer_never_acquires(tmp_path,monkeypatch):
    (tmp_path/"model.safetensors").write_bytes(b"corrupt")
    calls=[]
    def snapshot_download(**kw):
        calls.append(kw);return str(tmp_path)
    monkeypatch.setitem(sys.modules,"huggingface_hub",SimpleNamespace(snapshot_download=snapshot_download))
    with pytest.raises(ValueError,match="SHA-256 mismatch"):
        trained_models.resolve_runtime_trained_model("BAAI/bge-reranker-v2-m3",_REVISION,_digest(b"expected"),allow_download=True)
    assert [x["local_files_only"] for x in calls]==[True]
