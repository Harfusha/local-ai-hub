import os

import pytest

from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize(("library", "disabled", "limit"), [
    ("cuda_v12", "0", None),
    ("", "0", None),
    ("cuda_v13", "1", None),
    ("cuda_v13", "0", "524288000"),
    ("cpu", "0", None),
])
def test_managed_cache_respects_driver_and_operator_settings(tmp_path, monkeypatch, library, disabled, limit):
    monkeypatch.setenv("CUDA_CACHE_DISABLE", disabled)
    monkeypatch.setenv("CUDA_CACHE_PATH", str(tmp_path / "custom"))
    monkeypatch.delenv("CUDA_CACHE_MAXSIZE", raising=False)
    if limit:
        monkeypatch.setenv("CUDA_CACHE_MAXSIZE", limit)
    runtime = OllamaRuntime({
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "ollama": {"llm_library": library},
    })
    env = runtime._configured_environment()
    expected = limit
    if os.name == "nt" and library != "cpu" and disabled == "0" and not limit:
        expected = "4294967296"
    assert env.get("CUDA_CACHE_MAXSIZE") == expected
    assert env["CUDA_CACHE_PATH"] == str(tmp_path / "custom")
    assert env["CUDA_CACHE_DISABLE"] == disabled
    assert os.environ.get("CUDA_CACHE_MAXSIZE") == limit


@pytest.mark.skipif(os.name != "nt", reason="Windows Ollama packaging")
@pytest.mark.parametrize(("cap", "both", "override", "expected"), [
    (12.0, True, "", "cuda_v12"),
    (12.0, False, "", None),
    (8.9, True, "", None),
    (12.0, True, "cuda_v13", "cuda_v13"),
    (12.0, True, "cpu", "cpu"),
])
def test_cold_start_library_selection(tmp_path, monkeypatch, cap, both, override, expected):
    monkeypatch.delenv("OLLAMA_LLM_LIBRARY", raising=False)
    monkeypatch.setenv("CUDA_MODULE_LOADING", "EAGER")
    if override:
        monkeypatch.setenv("OLLAMA_LLM_LIBRARY", override)
    monkeypatch.setattr("local_ai_hub.ollama.shutil.which", lambda _: str(tmp_path / "ollama.exe"))
    for version in (["cuda_v12", "cuda_v13"] if both else ["cuda_v13"]):
        dll = tmp_path / "lib" / "ollama" / version / "ggml-cuda.dll"
        dll.parent.mkdir(parents=True)
        dll.touch()
    runtime = OllamaRuntime({
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "_hardware": {"gpus": [{"backend": "cuda", "compute_cap": cap}]},
    })
    env = runtime._configured_environment()
    assert env.get("OLLAMA_LLM_LIBRARY") == expected
    assert env["CUDA_MODULE_LOADING"] == "EAGER"


@pytest.mark.parametrize("precision", ["q4_0", "q8_0", "f16"])
def test_precision_matches_managed_profile(tmp_path, precision):
    runtime = OllamaRuntime({
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "ollama": {"kv_cache_type": precision},
    })
    assert runtime._configured_environment()["OLLAMA_KV_CACHE_TYPE"] == precision
    assert runtime._expected_managed_profile()["kv_cache_type"] == precision
