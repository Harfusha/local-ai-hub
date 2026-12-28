"""Exact stale inventory reclaim, using fake transport and no model process."""
import io
import json
from unittest.mock import patch

import pytest
from local_ai_hub.ollama import OllamaRuntime


def _runtime(tmp_path):
    runtime = OllamaRuntime({"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
                             "ollama": {"enabled": True, "request_attempts": 2},
                             "llama_cpp": {"mode": "off"}})
    row = {"name": "fixture", "backend": "ollama", "endpoint_id": runtime.base_url,
           "endpoint_url": runtime.base_url, "digest": "a" * 64, "context_length": 8192}
    return runtime, row


def _snapshot(*rows, complete=True):
    return {"complete": complete, "models": list(rows)}


@pytest.mark.parametrize("installed_digest", ["b" * 64, None])
def test_exact_old_resident_unloads_without_installed_digest(tmp_path, installed_digest):
    runtime, row = _runtime(tmp_path)
    with (patch.object(runtime, "loaded_model_inventory", return_value=_snapshot(row)) as inventory,
          patch.object(runtime, "model_digest", return_value=installed_digest) as installed,
          patch("local_ai_hub.ollama.urlopen", return_value=io.BytesIO(b'{"done":true,"done_reason":"unload"}\n')) as transport):
        assert runtime.unload_inventory_model(row)
    assert inventory.call_count == 2
    assert installed.call_count == 0
    assert transport.call_count == 1
    request = transport.call_args.args[0]
    assert request.full_url == runtime.base_url + "/api/generate"
    sent = json.loads(request.data)
    assert sent["model"] == "fixture" and sent["prompt"] == "" and sent["keep_alive"] == 0
    assert sent["options"]["num_predict"] == 0


@pytest.mark.parametrize("drift", ["digest", "endpoint_id", "endpoint_url", "backend", "duplicate", "missing", "incomplete", "unknown_digest"])
def test_exact_unload_rechecks_current_worker_before_physical_send(tmp_path, drift):
    runtime, row = _runtime(tmp_path)
    changed = dict(row)
    snapshot = None
    if drift == "digest": changed["digest"] = "b" * 64
    elif drift == "endpoint_id": changed["endpoint_id"] = "http://127.0.0.1:11499"
    elif drift == "endpoint_url": changed["endpoint_url"] = "http://127.0.0.1:11499"
    elif drift == "backend": changed["backend"] = "llama.cpp-cuda"
    elif drift == "unknown_digest": changed["digest"] = ""
    elif drift == "duplicate": snapshot = _snapshot(row, row)
    elif drift == "missing": snapshot = _snapshot()
    elif drift == "incomplete": snapshot = _snapshot(row, complete=False)
    if snapshot is None: snapshot = _snapshot(changed)
    with (patch.object(runtime, "loaded_model_inventory", side_effect=[_snapshot(row), snapshot]) as inventory,
          patch.object(runtime, "model_digest", return_value="b" * 64),
          patch("local_ai_hub.ollama.urlopen") as transport):
        assert runtime.unload_inventory_model(row) is False
    assert inventory.call_count == 2
    transport.assert_not_called()


def test_ordinary_generation_and_name_only_unload_remain_blocked_for_stale_alias(tmp_path):
    runtime, row = _runtime(tmp_path)
    with (patch.object(runtime, "loaded_model_inventory", return_value=_snapshot(row)),
          patch.object(runtime, "model_digest", return_value="b" * 64),
          patch("local_ai_hub.ollama.urlopen") as transport):
        result = runtime.request_stream("/api/generate", {"model": "fixture", "prompt": "test"}, None)
        assert result["error_code"] == "model_identity_changed" and result["operation_not_started"] is True
        assert runtime.unload_inventory_model({"name": "fixture", "backend": "ollama"}) is False
    transport.assert_not_called()


def test_exact_unload_receipt_does_not_authorize_generation(tmp_path):
    runtime, row = _runtime(tmp_path)
    with (patch.object(runtime, "loaded_model_inventory", return_value=_snapshot(row)),
          patch.object(runtime, "model_digest", return_value="b" * 64),
          patch("local_ai_hub.ollama.urlopen") as transport):
        result = runtime._request_stream_tracked("/api/generate", {"model": "fixture", "prompt": "test"}, None,
            force_ollama=True, exact_unload=(row["endpoint_id"], row["digest"]))
        assert result["operation_not_started"] is True and result["terminal"] is True
    transport.assert_not_called()


def test_exact_unload_after_unknown_response_is_never_replayed(tmp_path):
    runtime, row = _runtime(tmp_path)
    with (patch.object(runtime, "loaded_model_inventory", return_value=_snapshot(row)),
          patch.object(runtime, "model_digest", return_value="b" * 64),
          patch("local_ai_hub.ollama.urlopen", side_effect=[io.BytesIO(b''), io.BytesIO(b'{"done":true,"done_reason":"unload"}\n')]) as transport):
        assert runtime.unload_inventory_model(row) is False
    assert transport.call_count == 1
