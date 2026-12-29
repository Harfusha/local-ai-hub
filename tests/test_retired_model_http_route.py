from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_ai_hub import http_server
from local_ai_hub.service_commands import ServiceCommandMixin


def test_http_eval_suite_rejects_retired_model_before_backend_or_scheduler_access(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    backend_accesses = []
    scheduler_accesses = []

    class Tripwire:
        def __init__(self, accesses):
            self.accesses = accesses

        def __getattr__(self, name):
            self.accesses.append(name)
            raise AssertionError(f"retired-model request accessed {name}")

    services = SimpleNamespace(
        config={"models": {}},
        runtime=Tripwire(backend_accesses),
        scheduler=Tripwire(scheduler_accesses),
    )
    service_results = []

    def eval_suite(payload):
        result = ServiceCommandMixin.eval_suite(services, payload)
        service_results.append(result)
        return result

    services.eval_suite = eval_suite
    app = SimpleNamespace(
        config={
            "features": {"tasks": True, "local_models": True},
            "ollama": {"enabled": True},
            "models": {"general": "fixture-model"},
        },
        debug_traces=SimpleNamespace(enabled=True),
        services=services,
        telemetry=None,
        recovery=SimpleNamespace(available=True),
        _closed=False,
        runtime_install_id="fixture-install",
        runtime_source_sha256="fixture-source",
    )
    for component in http_server.READINESS_COMPONENTS:
        if not hasattr(app, component):
            setattr(app, component, object())
    monkeypatch.setattr(http_server, "APP", app)

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = Request(
            f"http://127.0.0.1:{server.server_port}/api/task/eval_suite",
            data=json.dumps({
                "model": "qwen2.5-coder:3b",
                "cases": [{"id": "case1", "input": "x", "expected": "y"}],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=5) as response:
                raise AssertionError(f"expected HTTP 409, received {response.status}")
        except HTTPError as exc:
            result = json.loads(exc.read())
            assert exc.code == 409, result
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    assert result["success"] is False
    assert result["status_code"] == 409
    assert result["error_code"] == "model_retired_on_host"
    assert service_results[0]["error_code"] == "model_retired_on_host"
    assert result["request_not_sent"] is True
    assert result["operation_not_started"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert backend_accesses == []
    assert scheduler_accesses == []
