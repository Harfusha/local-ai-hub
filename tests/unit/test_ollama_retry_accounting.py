from urllib.error import URLError

import pytest

from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("interruptible", [False, True])
@pytest.mark.parametrize("failures, expected_retries", [(1, 0), (2, 1)])
def test_retry_count_tracks_requests_not_configured_attempts(monkeypatch, interruptible, failures, expected_retries):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True, "request_attempts": 5, "retry_delay_seconds": 0}}
    runtime.base_url = "http://127.0.0.1:1"
    runtime.timeout = 10
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        if len(calls) < failures:
            raise URLError("unavailable")
        raise TimeoutError("deadline")

    monkeypatch.setattr("local_ai_hub.ollama.urlopen", fail)
    monkeypatch.setattr("local_ai_hub.ollama._open_interruptible_response", fail)
    result = runtime.request("/api/test", {}, should_stop=(lambda: False) if interruptible else None)

    assert len(calls) == failures
    assert result["_lah_retry_count"] == expected_retries
