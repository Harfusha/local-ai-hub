import io
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from local_ai_hub import llama_cpp


@pytest.mark.parametrize("bad", [
    b"not-json",
    b"{}",
    b'{"data":[{"id":"a"},{}]}',
    b'{"data":[{"id":"a"},{"id":"a"}]}',
    OSError("unavailable"),
])
def test_failed_probe_cannot_supply_complete_inventory(monkeypatch, bad):
    router = llama_cpp.LlamaCppRouter({})
    responses = [bad, b'{"data":[{"id":"a"}]}']

    def open_response(*_args):
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return io.BytesIO(response)

    monkeypatch.setattr(llama_cpp, "_open_managed_route_response", open_response)
    monkeypatch.setattr(llama_cpp, "_cancel_response_on_stop", lambda *_args: nullcontext())
    url = "http://127.0.0.1:1234"
    assert router._model_info(url) == {}
    assert router._model_info(url, strict=True) == {"a": {"id": "a"}}
    assert responses == []


def test_valid_empty_inventory_is_cached(monkeypatch):
    router = llama_cpp.LlamaCppRouter({})
    open_response = Mock(return_value=io.BytesIO(b'{"data":[]}'))
    monkeypatch.setattr(llama_cpp, "_open_managed_route_response", open_response)
    monkeypatch.setattr(llama_cpp, "_cancel_response_on_stop", lambda *_args: nullcontext())
    url = "http://127.0.0.1:1234"
    assert router._model_info(url) == {}
    assert router._model_info(url, strict=True) == {}
    open_response.assert_called_once()


def test_inventory_unload_binds_alias_to_its_own_endpoint():
    router = llama_cpp.LlamaCppRouter({"llama_cpp": {"mode": "on", "models": {
        "first": {"url": "http://127.0.0.1:1234", "served_model": "alias"},
        "second": {"url": "http://127.0.0.1:1235", "served_model": "other"},
    }}})
    assert router.inventory_route_matches("alias", "alias", "http://127.0.0.1:1234")
    assert not router.inventory_route_matches("alias", "alias", "http://127.0.0.1:1235")
    assert not router.inventory_route_matches("first", "other", "http://127.0.0.1:1234")
    router._hardware_allows = lambda: False
    assert router.inventory_route_matches("first", "alias", "http://127.0.0.1:1234")
