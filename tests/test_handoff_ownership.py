from types import SimpleNamespace

from local_ai_hub.ollama import OllamaRuntime


def test_handoff_requires_owned_process_and_exact_endpoint(monkeypatch, tmp_path):
    runtime = SimpleNamespace(_read_managed_owner=lambda: {"pid": 42}, state_dir=tmp_path,
                              managed_name="ollama", base_url="http://127.0.0.1:1234",
                              llama_cpp_managed=SimpleNamespace(process_identity=lambda: (42, 1),
                                  _port_and_url=lambda: (5678, "http://127.0.0.1:5678")))
    monkeypatch.setattr("local_ai_hub.ollama.process_owner_state", lambda *_: "owned")
    check = lambda row: OllamaRuntime.owns_inventory_row(runtime, row)
    assert check({"backend": "ollama", "endpoint_id": runtime.base_url})
    assert not check({"backend": "ollama", "endpoint_id": "http://other"})
    assert check({"backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:5678"})
    monkeypatch.setattr("local_ai_hub.ollama.process_owner_state", lambda *_: "unknown")
    assert not check({"backend": "ollama", "endpoint_id": runtime.base_url})
