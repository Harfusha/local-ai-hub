"""The compound resident-general endpoint requires a structured-response backend."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from threading import Thread
from unittest.mock import Mock

import pytest

from local_ai_hub import http_server
from local_ai_hub.basalt_profiles import MINICPM_MODEL, MINICPM_PROFILE
from local_ai_hub.basalt_routes import configured_basalt_routes
from local_ai_hub.features import FeatureSet
from test_http_models_get_t18 import _resident_general_fixture
from test_minicpm_predispatch import _configure_mini
from test_proxy_execution_admission import proxy_service


@pytest.mark.parametrize("ordinary", [False, True])
def test_plain_only_general_not_advertised_on_real_loopback(tmp_path, monkeypatch, ordinary):
    row = {"name": MINICPM_MODEL, "model": MINICPM_MODEL, "backend": "basalt-cuda",
           "status": "loaded", "identity_verified": True, "digest": "a" * 64,
           "context_length": 32768}
    app, router = _resident_general_fixture(
        model=MINICPM_MODEL, inventory={"complete": True, "models": [row]},
    )
    cfg = app.config
    cfg["basalt"]["models"][MINICPM_MODEL].update(
        native_profile=MINICPM_PROFILE, cuda_dll_dir="fixture-cuda", identity_proof="fixture-proof.json",
    )
    cfg["server"] = {"bind": "127.0.0.1", "state_dir": str(tmp_path)}
    cfg["telemetry"] = {"mode": "off"}
    if ordinary:
        cfg["ollama"]["enabled"] = True
        cfg["models"].update(primary="ordinary", fast_code="ordinary")
    assert MINICPM_MODEL in configured_basalt_routes(cfg)
    # This route-only fix deliberately does not change global task feature
    # selection; mixed and Mini-only configurations retain that snapshot.
    tasks = FeatureSet(cfg).tasks
    monkeypatch.setattr(http_server, "APP", app)
    with ThreadingHTTPServer(("127.0.0.1", 0), http_server.Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            connection.request("GET", "/api/models/resident?role=general")
            response = connection.getresponse()
            body = json.loads(response.read())
            assert response.status == 200 and body["success"] is True
            route = body["role_projection"]
            assert route["configured_model"] == MINICPM_MODEL
            assert route["text_model_tasks"] is tasks
            assert route["eligible"] is False and route["model"] is None
            assert route["reason"] == "general_model_plain_text_only"
            router.supports.assert_not_called()
            router.resident_role_inventory.assert_not_called()
            router.model_digest.assert_not_called()
            router.prepare.assert_not_called()
            app.runtime.loaded_model_inventory.assert_not_called()
            app.scheduler.submit_resident_basalt.assert_not_called()
        finally:
            connection.close()
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()


def test_mini_compound_post_already_refuses_before_identity_but_explicit_plain_proxy_works(tmp_path):
    service, runtime, scheduler, _ = proxy_service(tmp_path)
    _configure_mini(service, runtime)
    service.config["models"]["general"] = MINICPM_MODEL
    runtime._recheck_expected_model_digest = Mock(side_effect=AssertionError("known unsupported schema must not probe identity"))
    base = {"model": MINICPM_MODEL, "messages": [{"role": "user", "content": "Synthetic plain request"}],
            "think": False, "stream": False, "options": {"num_predict": 64}}
    result = service.proxy_request("/api/chat", {**base, "format": {"type": "object"},
        "expected_model_digest": "a" * 64, "resident_only": {"role": "general", "context_tokens": 32768},
        "execution_budget": {"timeout_seconds": 2, "max_model_calls": 1, "max_retries": 0,
                             "max_model_switches": 0, "max_auxiliary_calls": 0}}, source="proxy:/api/chat")
    assert result["error_code"] == "basalt_mini_request_unsupported" and result["operation_not_started"]
    assert result["request_not_sent"] and not result["outcome_unknown"] and not result["retryable"]
    assert not runtime.calls and not scheduler.calls
    direct = service.proxy_request("/api/chat", base, source="proxy:agent")
    assert direct.get("response") == "ERROR", direct
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == MINICPM_MODEL
    runtime._recheck_expected_model_digest.assert_not_called()
