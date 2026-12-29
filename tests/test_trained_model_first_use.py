"""First-use and offline restart with an isolated, synthetic HF store."""
import hashlib
import sys
from types import SimpleNamespace

import pytest

from local_ai_hub import trained_models as models


LAYA = "Harfusha/local-ai-hub-laya-run-expanded"
RERANKER = "BAAI/bge-reranker-v2-m3"
REVISION = "a" * 40


@pytest.mark.parametrize("repo", [models.TRAINED_BGE_EMBEDDER, RERANKER, LAYA])
def test_pinned_first_use_and_offline_reuse(tmp_path, monkeypatch, repo):
    root = tmp_path / "snapshots" / REVISION
    files = {"model.safetensors": b"synthetic " + repo.encode()}
    if repo == LAYA:
        extras = ("encoder/config.json", "tokenizer/tokenizer.json", "tokenizer/tokenizer_config.json",
                  "rl_agent_config.json")
    else:
        extras = ("config.json", "tokenizer.json", "tokenizer_config.json")
        extras += (("modules.json", "1_Pooling/config.json") if repo == models.TRAINED_BGE_EMBEDDER
                   else ("sentencepiece.bpe.model", "special_tokens_map.json"))
    files.update(dict.fromkeys(extras, b"{}"))
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    calls = []

    def snapshot_download(*, repo_id, revision, allow_patterns, local_files_only):
        assert repo_id == repo and revision == REVISION
        assert allow_patterns == models.TRAINED_MODEL_FILES[repo]
        calls.append(local_files_only)
        if not local_files_only:
            for name, data in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        if not root.exists():
            raise FileNotFoundError("cache miss")
        return str(root)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))

    def resolve(allowed):
        if repo == LAYA:
            path, revision, observed = models.resolve_laya_checkpoint(
                {"hf_repo_id": repo, "hf_revision": REVISION, "hf_sha256": hashes},
                {"allow_laya_downloads": allowed, "allow_hf_downloads": not allowed},
            )
            assert (revision, observed) == (REVISION, hashes)
            return path
        return str(models.resolve_runtime_trained_model(
            repo, REVISION, hashes["model.safetensors"], allow_download=allowed,
        ))

    with pytest.raises(FileNotFoundError, match="downloads disabled: cache miss"):
        resolve(False)
    assert calls == [True] and not root.exists()
    assert resolve(True) == str(root)
    assert resolve(False) == str(root)
    assert calls == [True, True, False, True]
    (root / "model.safetensors").write_bytes(b"corrupt")
    (root / extras[0]).unlink()
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        resolve(True)
    assert calls[-1] is True and calls.count(False) == 1


@pytest.mark.parametrize("repo", [models.TRAINED_BGE_EMBEDDER, RERANKER])
def test_laya_opt_in_does_not_authorize_another_family(repo):
    source, missing = models.laya_checkpoint_configuration({"hf_repo_id": repo, "hf_revision": REVISION})
    assert (source, missing) == ("hf", ("hf_repo_id",))


def test_download_requires_weight_hash_before_cache_lookup(monkeypatch):
    def unexpected(**kwargs):
        pytest.fail("unverified weights must not be fetched")

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=unexpected))
    with pytest.raises(ValueError, match="model.safetensors"):
        models.download_trained_model(RERANKER, REVISION, {"config.json": "1" * 64}, allow_download=True)
