import tomllib
from pathlib import Path


def test_checkout_and_packaged_defaults_have_the_same_values():
    root = Path(__file__).resolve().parents[1]
    checkout = tomllib.loads((root / "defaults.toml").read_text(encoding="utf-8"))
    packaged = tomllib.loads((root / "src/local_ai_hub/defaults.toml").read_text(encoding="utf-8"))
    assert checkout == packaged
    assert checkout["llama_cpp"]["models"] == {}
    retired = checkout["laya"]["runtime"]
    assert retired["checkpoint_path"] == retired["hf_repo_id"] == retired["hf_revision"] == ""
    assert retired["expected_sha256"] == retired["hf_sha256"] == {}
    assert checkout["scheduler"]["model_vram_estimates_bytes"]["qwen3.5:4b-q4_K_M"] == 12 * 1024**3
