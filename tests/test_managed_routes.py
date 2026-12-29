from pathlib import Path

from local_ai_hub.managed_routes import managed_model_names
from local_ai_hub.llama_cpp import LlamaCppRouter
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
from local_ai_hub.ollama_subagents import OllamaSubagentCatalog


def test_shipped_managed_defaults_do_not_select_retired_models():
    import tomllib
    from importlib.resources import files

    defaults = tomllib.loads(files("local_ai_hub").joinpath("defaults.toml").read_text(encoding="utf-8"))
    settings = defaults["llama_cpp"]
    assert settings["models"] == {}
    assert managed_model_names(settings) == ()
    assert settings["managed_model_filename"] == "hub-managed.gguf"


def test_multiple_cuda_models_are_exactly_selected_and_have_independent_presets(tmp_path):
    settings = {'mode': 'on', 'backend': 'cuda', 'managed_with_ollama': True,
                'managed_model_logicals': ['minicpm', 'qwen'], 'models': {
                    'minicpm': {'url': 'http://localhost:12438', 'served_model': 'hub-minicpm', 'model_filename': 'mini.gguf', 'context_length': 131072, 'no_host': True, 'fit': 'off'},
                    'qwen': {'url': 'http://localhost:12438', 'served_model': 'hub-qwen', 'model_filename': 'qwen.gguf', 'context_length': 65536, 'load_mode': 'dio'},
                    'not-selected': {'url': 'http://localhost:12438', 'served_model': 'other'},
                }}
    config = {'server': {'state_dir': str(tmp_path)}, 'ollama': {'enabled': True}, 'llama_cpp': settings}
    runtime = LlamaCppManagedRuntime(config)
    runtime.model_dir.mkdir(parents=True)
    for name in ('mini.gguf', 'qwen.gguf'):
        (runtime.model_dir/name).write_bytes(b'dummy')
    assert runtime._configured_routes() == (12438, [('hub-minicpm','minicpm'), ('hub-qwen','qwen')])
    assert not runtime._uses_global_model_file()
    runtime._write_preset()
    preset=(runtime.runtime_dir/'hub.models.ini').read_text(encoding='utf-8')
    assert '[hub-minicpm]' in preset and '[hub-qwen]' in preset and '[other]' not in preset
    assert 'models-max = 1' in preset and 'no-host = true' in preset and 'fit = off' in preset
    assert 'ctx-size = 131072' in preset and 'ctx-size = 65536' in preset
    router = LlamaCppRouter(config)
    assert router.supports_model('minicpm') and router.supports_model('qwen')
    assert not router.supports_model('not-selected')
    catalog = OllamaSubagentCatalog(config)
    assert catalog.is_managed_model('minicpm') and catalog.is_managed_model('qwen')
    assert not catalog.is_managed_model('not-selected')


def test_route_selection_rejects_ambiguous_malformed_or_duplicate_names():
    assert managed_model_names({'managed_model_logical': 'one'}) == ('one',)
    assert managed_model_names({'managed_model_logicals': ['one','two']}) == ('one','two')
    for bad in ({'managed_model_logical':'one','managed_model_logicals':['two']},
                {'managed_model_logicals':['one','one']}, {'managed_model_logicals':'one'},
                {'managed_model_logicals':[' one']}, {'managed_model_logicals':[]}, {'managed_model_logical':None}):
        assert managed_model_names(bad) == ()

def test_opencode_never_reuses_approximate_generation_for_changed_numbers():
    from local_ai_hub.service_commands import _proxy_semantic_scope
    for n in (42, 123):
        query = f"Return strict JSON for {n} + 17."
        payload = {'model': 'minicpm', 'messages': [{'role': 'user', 'content': query}]}
        assert _proxy_semantic_scope('/api/chat', 'minicpm', 'proxy:opencode', None, payload, query) is None

def test_mixed_inventory_lists_both_managed_models_and_preserves_ollama_vision():
    from unittest.mock import Mock
    from local_ai_hub.ollama import OllamaRuntime
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {'llama_cpp': {'managed_with_ollama': True, 'managed_model_logicals': ['mini', 'qwen'], 'fallback_to_ollama': False,
        'models': {'mini': {'context_length': 131072}, 'qwen': {'context_length': 65536}}}}
    runtime._meta_cache = {}; runtime._meta_cache_at = {}
    runtime.request = Mock(return_value={'models': [{'name': 'vision', 'digest': 'a'*64}, {'name': 'mini', 'digest': 'b'*64}]})
    runtime._online_llama_cpp_models = Mock(return_value=['mini','qwen','unselected'])
    assert runtime.installed_models() == ['vision', 'mini', 'qwen']
    rows = {r['name']: r for r in runtime.model_listing_inventory()['models']}
    assert rows['vision']['backend'] == 'ollama' and rows['vision']['digest'] == 'a'*64
    assert rows['mini']['backend'] == 'llama.cpp' and rows['mini']['digest'] is None
    assert rows['qwen']['context_length'] == 65536
    runtime._meta_cache = {}; runtime._meta_cache_at = {}; runtime._online_llama_cpp_models = Mock(return_value=None)
    assert runtime.installed_models() == ['vision']
    assert runtime.model_listing_inventory()['complete'] is False

def test_explicit_route_directory_preserves_pinned_identity_and_confinement(tmp_path):
    import hashlib
    import pytest

    external = tmp_path / "canonical"
    external.mkdir()
    content = b"GGUF" + bytes(32)
    model = external / "candidate.gguf"
    model.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    entry = {"url": "http://127.0.0.1:12438", "served_model": "candidate-alias",
             "model_dir": str(external), "model_filename": model.name,
             "model_sha256": digest, "context_length": 131072}
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "llama_cpp": {"mode": "on", "backend": "cuda",
                            "managed_model_logicals": ["candidate"], "models": {"candidate": entry}}}
    runtime = LlamaCppManagedRuntime(config)
    runtime._write_preset(device="CUDA0")
    preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    assert "[candidate-alias]" in preset and "ctx-size = 131072" in preset
    assert model.as_posix() in preset
    assert LlamaCppRouter(config).supports_model("candidate")
    assert runtime.verified_preset_model_digest("candidate") == digest
    entry["model_dir"] = str(tmp_path)
    assert runtime.verified_preset_model_digest("candidate") is None
    entry["model_dir"] = str(external)
    entry["model_filename"] = "../candidate.gguf"
    with pytest.raises(ValueError, match="asset filename"):
        runtime._write_preset(device="CUDA0")
    entry["model_filename"] = model.name
    entry["model_sha256"] = "0" * 64
    with pytest.raises(RuntimeError, match="wrong SHA-256"):
        runtime._write_preset(device="CUDA0")
    entry["model_dir"] = "relative"
    with pytest.raises(ValueError, match="absolute directory"):
        runtime._write_preset(device="CUDA0")


def test_legacy_managed_model_directory_still_applies(tmp_path):
    import hashlib

    content = b"GGUF" + bytes(32)
    entry = {"url": "http://127.0.0.1:12438", "model_filename": "legacy.gguf",
             "model_sha256": hashlib.sha256(content).hexdigest()}
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)},
        "llama_cpp": {"mode": "on", "backend": "cuda", "managed_model_logicals": ["legacy"],
                      "models": {"legacy": entry}}})
    runtime.model_dir.mkdir(parents=True)
    (runtime.model_dir / "legacy.gguf").write_bytes(content)
    runtime._write_preset(device="CUDA0")
    assert runtime.verified_preset_model_digest("legacy") == entry["model_sha256"]
