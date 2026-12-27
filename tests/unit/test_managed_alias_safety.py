import pytest

from local_ai_hub.config import ConfigError, validate_config
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
from local_ai_hub.llm_context_recovery import recovery_route


@pytest.mark.parametrize("alias", [None, 42, "", " x", "x\n[other]", 'x"\nmodel = other', "*", "x;comment"])
def test_unsafe_alias_rejected_before_preset(tmp_path, alias):
    models = {"logical": {"url": "http://127.0.0.1:12438", "served_model": alias}}
    with pytest.raises(ConfigError, match="safe model alias"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "llama_cpp": {"models": models}})
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {"models": models}})
    with pytest.raises(ValueError, match="Invalid managed"):
        runtime._configured_routes()


def test_duplicate_alias_never_silently_drops_route(tmp_path):
    models = {name: {"url": "http://127.0.0.1:12438", "served_model": "same"} for name in ("one", "two")}
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {"models": models}})
    with pytest.raises(ValueError, match="Duplicate"):
        runtime._configured_routes()


def test_recovery_alias_cannot_shadow_configured_model(tmp_path):
    first = {"url": "http://127.0.0.1:12438", "served_model": "one",
             "model_filename": "one.gguf", "context_length": 4096}
    collision = recovery_route("one", first)["served_model"]
    second = {"url": "http://127.0.0.1:12438", "served_model": collision,
              "model_filename": "two.gguf", "context_length": 4096}
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)},
                                     "llama_cpp": {"models": {"one": first, "two": second}}})
    runtime.model_dir.mkdir(parents=True)
    for name in ("one.gguf", "two.gguf"):
        (runtime.model_dir / name).write_bytes(b"fixture")
    with pytest.raises(ValueError, match="recovery alias conflicts"):
        runtime._write_preset()
