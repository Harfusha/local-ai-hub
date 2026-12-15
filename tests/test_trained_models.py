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


@pytest.mark.parametrize("allow_download,local_only", [(False, True), (True, False)])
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


def test_laya_hugging_face_configuration_requires_pin_and_hashes():
    source, missing = trained_models.laya_checkpoint_configuration(
        {"hf_repo_id": _LAYA_MODEL, "hf_revision": "main", "hf_sha256": {}}
    )

    assert source == "hf"
    assert {"hf_revision", "hf_sha256"}.issubset(missing)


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
