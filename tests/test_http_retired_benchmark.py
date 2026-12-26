"""Exercise retired-model rejection through a real isolated HTTP server."""

import json
from urllib import request
from urllib.error import HTTPError
from unittest.mock import Mock

from local_ai_hub.benchmark import HardwareBenchmarkRunner
from tests.test_http_route_operation_acceptance import running_http_hub


def test_http_retired_benchmark_never_calls_backend(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    enable = request.Request(base_url + "/api/config/update", data=b'{"settings":{"telemetry.mode":"full"}}',
                             headers={"Content-Type": "application/json"})
    with request.urlopen(enable, timeout=15) as response:
        assert json.load(response)["success"] is True
    runtime, scheduler = Mock(), Mock()
    app.benchmark_runner = HardwareBenchmarkRunner(
        tmp_path / "benchmarks.json", runtime=runtime, scheduler=scheduler, config={},
    )
    payload = {"model": "registry.ollama.ai/library/qwen2.5-coder:3b", "prompt": "test", "num_tokens": 1}
    req = request.Request(base_url + "/api/benchmark/run", data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
    try:
        response = request.urlopen(req, timeout=15)
    except HTTPError as exc:
        response = exc
    with response:
        assert response.status == 409
        result = json.load(response)
    assert result["success"] is False
    assert result.get("operation_not_started") and result.get("terminal") and not result.get("retryable"), result
    assert not runtime.mock_calls and not scheduler.mock_calls
