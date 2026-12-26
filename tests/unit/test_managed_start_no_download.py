from unittest.mock import patch

import pytest

from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


@pytest.mark.parametrize("lazy", [False, True])
def test_request_start_never_downloads_runtime(tmp_path, lazy):
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {"mode": "on", "lazy_load_models": lazy},
    })
    with (patch.object(runtime, "is_online", return_value=False),
          patch.object(runtime, "provision", side_effect=RuntimeError("not provisioned")) as provision):
        assert runtime.ensure_running() is False
    provision.assert_called_once_with(allow_download=False)
