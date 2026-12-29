import json

import pytest

from local_ai_hub.config import ConfigError, load_config
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


def _load_route(tmp_path, model_dir):
    config_file = tmp_path / "fixture.toml"
    config_file.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[llama_cpp.models.route_fixture]\n'
        'url = "http://127.0.0.1:12441"\n'
        f'model_dir = {json.dumps(model_dir)}\n',
        encoding="utf-8",
    )
    return load_config(
        config_file, probe_hardware=False, include_capability_evidence=False,
        include_runtime_overrides=False,
    )


def test_route_model_dir_survives_config_and_runtime(tmp_path):
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    config = _load_route(tmp_path, str(model_dir))
    entry = config["llama_cpp"]["models"]["route_fixture"]
    assert entry["model_dir"] == str(model_dir)
    serialized = json.loads(json.dumps(entry))
    runtime = LlamaCppManagedRuntime(config)
    assert runtime._route_model_dir(serialized) == model_dir.resolve()


@pytest.mark.parametrize("model_dir", ["relative/models", "", 123])
def test_route_model_dir_rejects_invalid_override(tmp_path, model_dir):
    with pytest.raises(ConfigError, match=r"llama_cpp\.models\.route_fixture\.model_dir"):
        _load_route(tmp_path, model_dir)
