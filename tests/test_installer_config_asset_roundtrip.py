from pathlib import Path

from local_ai_hub.background_gpu import preprocessing_model_roots
from local_ai_hub.config import load_config
from local_ai_hub.generator import generate_skill_markdown, generate_skill_references
from tools import windows_setup


def test_installer_preserves_explicit_model_paths_and_client_assets(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda _requested: {
        "profile": "cpu", "gpus": [], "ram": {"total_gb": 8},
    })
    monkeypatch.setattr(windows_setup, "_agents", lambda: {})
    models = tmp_path / "central-models"
    models.mkdir()
    source = tmp_path / "import.toml"
    source.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[preprocessing]\nmodels_dir = "{(models / ".." / models.name).as_posix()}"\n',
        encoding="utf-8",
    )
    work = tmp_path / "review"
    work.mkdir()
    install = tmp_path / "unused" / ".." / "hub"
    codex = tmp_path / "codex-profile"
    plan = windows_setup.review_installation({
        "config": str(source), "install_dir": str(install), "backend": "ollama",
        "settings": {"model_preprocessing": "fixture-preprocessing:latest", "semantic_search": False},
        "agent_paths": {"codex": str(codex)},
        "choices": {"pull_ollama_models": False, "download_hf_models": False},
    }, work)
    cfg = load_config(work / "config.toml", probe_hardware=False, include_capability_evidence=False)
    assert Path(cfg["setup"]["install_dir"]) == (tmp_path / "hub").resolve()
    assert Path(cfg["agent_paths"]["codex"]) == (tmp_path / "codex-profile").resolve()
    assert Path(plan["agent_locations"]["codex"]["path"]) == (tmp_path / "codex-profile").resolve()
    assert Path(cfg["preprocessing"]["models_dir"]).resolve() == models.resolve()
    assert preprocessing_model_roots(cfg)[0].resolve() == models.resolve()
    assert cfg["preprocessing"]["model"] == "fixture-preprocessing:latest"
    assert cfg["features"]["rag"] is False
    assert not any(row["selected"] for row in plan["models"] if row["source"] == "Ollama")
    again = load_config(work / "config.toml", probe_hardware=False, include_capability_evidence=False)
    assert generate_skill_markdown(cfg) == generate_skill_markdown(again)
    assert generate_skill_references(cfg) == generate_skill_references(again)
    assert not (tmp_path / "hub").exists()
