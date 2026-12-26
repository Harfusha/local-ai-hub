"""Check malformed benchmark input at the HTTP boundary without inference."""

import json
from urllib import request
from urllib.error import HTTPError
from urllib.parse import urlsplit
from unittest.mock import Mock

import pytest

from tests.test_http_route_operation_acceptance import running_http_hub
from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.client import HubClient


@pytest.mark.parametrize("num_tokens", [None, "invalid", {}, [], True, 0, -1, 1.5])
def test_invalid_benchmark_token_count_never_dispatches(running_http_hub, num_tokens):
    base_url, app = running_http_hub
    enable = request.Request(base_url + "/api/config/update", data=b'{"settings":{"telemetry.mode":"full"}}',
                             headers={"Content-Type": "application/json"})
    with request.urlopen(enable, timeout=15) as response:
        assert json.load(response)["success"] is True
    app.benchmark_runner = Mock()
    req = request.Request(base_url + "/api/benchmark/run", data=json.dumps({"num_tokens": num_tokens}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
    with pytest.raises(HTTPError) as error:
        request.urlopen(req, timeout=15)
    assert error.value.code == 400
    result = json.load(error.value)
    assert result["operation_not_started"] and result["terminal"] and not result["retryable"]
    app.benchmark_runner.run.assert_not_called()


def test_invalid_benchmark_model_and_prompt_never_dispatch(running_http_hub):
    base_url, app = running_http_hub
    enable = request.Request(base_url + "/api/config/update", data=b'{"settings":{"telemetry.mode":"full"}}',
                             headers={"Content-Type": "application/json"})
    with request.urlopen(enable, timeout=15):
        pass
    app.benchmark_runner = Mock()
    for payload in ({"model": {}}, {"model": None}, {"prompt": ["text"]}):
        req = request.Request(base_url + "/api/benchmark/run", data=json.dumps(payload).encode(),
                              headers={"Content-Type": "application/json"}, method="POST")
        with pytest.raises(HTTPError) as error:
            request.urlopen(req, timeout=15)
        assert error.value.code == 400
        assert json.load(error.value)["operation_not_started"]
    app.benchmark_runner.run.assert_not_called()


def test_invalid_benchmark_context_reports_http_failure(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    enable = request.Request(base_url + "/api/config/update", data=b'{"settings":{"telemetry.mode":"full"}}',
                             headers={"Content-Type": "application/json"})
    with request.urlopen(enable, timeout=15) as response:
        assert json.load(response)["success"] is True
    runtime, scheduler = Mock(), Mock()
    app.benchmark_runner = HardwareBenchmarkRunner(
        tmp_path / "bench.json", runtime=runtime, scheduler=scheduler, config={},
    )
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    try:
        result = client.post("/api/benchmark/run", {"model": "test-model", "context_tokens": 12})
    finally:
        client.close()
    assert result["status_code"] == 400 and not result.get("outcome_unknown")
    assert result["operation_not_started"] and result["terminal"] and not result["retryable"]
    assert not runtime.mock_calls and not scheduler.mock_calls


def test_benchmark_preparation_diagnostics_reach_http(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    enable = request.Request(base_url + "/api/config/update", data=b'{"settings":{"telemetry.mode":"full"}}',
                             headers={"Content-Type": "application/json"})
    with request.urlopen(enable, timeout=15):
        pass
    failure = {
        "stage": "model_preparation", "reason": "unclassified_failure",
        "exception_type": "ValueError", "generation_dispatched": False,
    }
    scheduler = Mock()
    scheduler.submit.return_value = {
        "success": False, "error_code": "model_preparation_failed",
        "error": "model_preparation: unclassified_failure", "preparation_failure": failure,
        "terminal": True, "retryable": False,
    }
    app.benchmark_runner = HardwareBenchmarkRunner(
        tmp_path / "bench.json", runtime=Mock(), scheduler=scheduler, config={},
    )
    req = request.Request(base_url + "/api/benchmark/run",
                          data=json.dumps({"model": "fixture-model", "prompt": "test", "num_tokens": 4}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
    try:
        response = request.urlopen(req, timeout=15)
    except HTTPError as exc:
        response = exc
    with response:
        body = json.load(response)
    assert body["success"] is False
    assert body["preparation_failure"] == failure
    scheduler.submit.assert_called_once()
