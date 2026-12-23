import json
from pathlib import Path
from shutil import copyfile

from local_ai_hub.config import load_config, runtime_override_path


def test_model_override_drops_only_inherited_artifact_pins(tmp_path, monkeypatch):
    from local_ai_hub import model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "capability_evidence_path", lambda config: None)
    monkeypatch.setattr(matrix, "load_execution_manifest", lambda config, **kwargs: {})
    copyfile(Path(__file__).resolve().parents[2] / "defaults.toml", tmp_path / "defaults.toml")
    config_path = tmp_path / "config.toml"
    header = '[local_ai_hub]\nconfig_schema_version = 1\n'
    config_path.write_text(header, encoding="utf-8")
    original = load_config(config_path, probe_hardware=False)["models"]
    assert original["embedding_revision"] and original["embedding_sha256"]
    assert original["reranker_revision"] and original["reranker_sha256"]

    config_path.write_text(
        header + '[models]\nembedding = "example/embedding"\nreranker = "example/reranker"\n',
        encoding="utf-8",
    )
    models = load_config(config_path, probe_hardware=False)["models"]
    for kind in ("embedding", "reranker"):
        assert all(f"{kind}_{suffix}" not in models for suffix in ("revision", "sha256", "digest"))

    revision = "a" * 40
    runtime_override_path(config_path).write_text(
        header + '[models]\nembedding_revision = ' + json.dumps(revision) + '\n', encoding="utf-8",
    )
    models = load_config(config_path, probe_hardware=False)["models"]
    assert models["embedding_revision"] == revision
    assert "embedding_sha256" not in models
    assert "reranker_revision" not in models

    runtime_override_path(config_path).write_text(
        header + '[models]\nembedding = "example/third"\n', encoding="utf-8",
    )
    config_path.write_text(
        header + '[models]\nembedding = "example/embedding"\nembedding_revision = '
        + json.dumps(revision) + '\n', encoding="utf-8",
    )
    models = load_config(config_path, probe_hardware=False)["models"]
    assert models["embedding"] == "example/third"
    assert "embedding_revision" not in models
    assert models["reranker_revision"] == original["reranker_revision"]


def test_hardware_model_overlay_does_not_inherit_shipped_pins(tmp_path, monkeypatch):
    from local_ai_hub import fp4_capabilities, hardware, model_capability_matrix

    monkeypatch.setattr(model_capability_matrix, "capability_evidence_path", lambda config: None)
    monkeypatch.setattr(model_capability_matrix, "load_execution_manifest", lambda config, **kwargs: {})
    monkeypatch.setattr(hardware, "detect_hardware", lambda profile: {"profile": "test"})
    monkeypatch.setattr(hardware, "profile_overrides", lambda profile, detected: {
        "models": {"embedding": "example/hardware-embedding", "reranker": "example/hardware-reranker"},
    })
    monkeypatch.setattr(fp4_capabilities, "static_fp4_routes", lambda *args: {})
    copyfile(Path(__file__).resolve().parents[2] / "defaults.toml", tmp_path / "defaults.toml")
    config_path = tmp_path / "config.toml"
    config_path.write_text('[local_ai_hub]\nconfig_schema_version = 1\n', encoding="utf-8")
    models = load_config(config_path)["models"]
    assert models["embedding"] == "example/hardware-embedding"
    assert models["reranker"] == "example/hardware-reranker"
    for kind in ("embedding", "reranker"):
        assert all(f"{kind}_{suffix}" not in models for suffix in ("revision", "sha256", "digest"))
