from __future__ import annotations

import json

import pytest

from local_ai_hub import client as client_module
from local_ai_hub.client import HubClient


def _client(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        "[server]\nport=39123\nstate_dir='" + (tmp_path / "state").as_posix() + "'\n"
        "[client]\nmax_request_timeout_seconds=5\n",
        encoding="utf-8",
    )
    return HubClient(config_path=str(config), auto_start=True)


@pytest.mark.parametrize("sent_attempt", [None, 2])
def test_get_reports_unsent_only_when_every_attempt_was_unsent(tmp_path, monkeypatch, sent_attempt):
    client = _client(tmp_path)
    client.auto_start = False
    attempts = []

    def pooled_open(*_args, **_kwargs):
        attempts.append(1)
        raise client_module._TransportFailure(OSError("transport lost"), request_not_sent=len(attempts) != sent_attempt)

    monkeypatch.setattr(client, "_pooled_open", pooled_open)
    result = client.get("/health")

    assert len(attempts) == 2
    assert result["status_code"] == 503
    assert bool(result.get("request_not_sent")) is (sent_attempt is None)


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("first_unsent", [False, True])
def test_retry_cancellation_preserves_earlier_send_evidence(tmp_path, monkeypatch, method, first_unsent):
    client = _client(tmp_path)
    attempts = []

    def pooled_open(*_args, **_kwargs):
        attempts.append(1)
        cancelled = len(attempts) > 1
        raise client_module._TransportFailure(
            OSError("transport lost"), request_not_sent=cancelled or first_unsent, cancelled=cancelled,
        )

    monkeypatch.setattr(client, "_pooled_open", pooled_open)
    monkeypatch.setattr(client, "ensure_server", lambda **_kwargs: True)
    if method == "GET":
        result = client.get("/health")
    else:
        result = client.post("/api/search", {"root": str(tmp_path), "query": "fixture"})

    if method == "POST" and not first_unsent:
        # Semantic search can start inference. An uncertain send must not replay.
        assert len(attempts) == 1
        assert result["outcome_unknown"] is True
        assert result.get("request_not_sent") is not True
        return
    assert len(attempts) == 2
    assert result["cancelled"] is True
    assert result["outcome_unknown"] is not first_unsent
    assert bool(result.get("request_not_sent")) is first_unsent


def test_warming_response_proves_get_was_sent_even_if_followups_fail(tmp_path, monkeypatch):
    client = _client(tmp_path)
    client.auto_start = False
    attempts = []

    def pooled_open(*_args, **_kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            return b'{"snapshot_warming":true,"retry_after_ms":10}'
        raise client_module._TransportFailure(ConnectionRefusedError("offline"), request_not_sent=True)

    monkeypatch.setattr(client, "_pooled_open", pooled_open)
    result = client.get("/health")

    assert len(attempts) == 2
    assert result["status_code"] == 503
    assert "request_not_sent" not in result


def test_mutating_post_retries_only_after_proven_pre_send_refusal(tmp_path, monkeypatch):
    client = _client(tmp_path)
    attempts = []
    starts = []

    def pooled_open(method, path, body, headers, timeout):
        attempts.append((method, path, bytes(body), dict(headers)))
        if len(attempts) == 1:
            raise client_module._TransportFailure(
                ConnectionRefusedError("offline"), request_not_sent=True
            )
        return b'{"success":true}'

    monkeypatch.setattr(client, "_pooled_open", pooled_open)
    monkeypatch.setattr(client, "ensure_server", lambda timeout=None: starts.append(timeout) or True)

    result = client.post("/api/tasks/checkpoint", {"task_id": "t1"}, request_id="stable-id")

    assert result == {"success": True}
    assert len(starts) == 1
    assert len(attempts) == 2
    assert attempts[0][2:] == attempts[1][2:]
    assert attempts[0][3]["X-LocalAI-Request-ID"] == "stable-id"


def test_mutating_post_never_retries_when_write_may_have_started(tmp_path, monkeypatch):
    client = _client(tmp_path)
    attempts = []
    starts = []

    def pooled_open(method, path, body, headers, timeout):
        attempts.append((method, path, bytes(body), dict(headers)))
        raise client_module._TransportFailure(OSError("connection reset"), request_not_sent=False)

    monkeypatch.setattr(client, "_pooled_open", pooled_open)
    monkeypatch.setattr(client, "ensure_server", lambda timeout=None: starts.append(timeout) or True)

    result = client.post("/api/tasks/checkpoint", {"task_id": "t1"}, request_id="stable-id")

    assert len(attempts) == 1
    assert starts == []
    assert result["outcome_unknown"] is True
    assert result["terminal"] is False
    assert result["retryable"] is False


def test_generated_tests_are_not_replayed_after_lost_response(tmp_path, monkeypatch):
    client = _client(tmp_path)
    attempts = []

    def pooled_open(*args, **kwargs):
        attempts.append(1)
        raise client_module._TransportFailure(OSError("connection reset"), request_not_sent=False)

    monkeypatch.setattr(client, "_pooled_open", pooled_open)
    monkeypatch.setattr(client, "ensure_server", lambda **kwargs: True)
    result = client.generate_tests_for_diff(root="fixture", diff="synthetic diff")
    assert len(attempts) == 1
    assert result["outcome_unknown"] and result["retryable"] is False


def test_pre_send_failure_without_startup_is_terminal_non_retryable(tmp_path, monkeypatch):
    client = _client(tmp_path)

    def pooled_open(*_args, **_kwargs):
        raise client_module._TransportFailure(
            ConnectionRefusedError("offline"), request_not_sent=True
        )

    monkeypatch.setattr(
        client,
        "_pooled_open",
        pooled_open,
    )
    monkeypatch.setattr(client, "ensure_server", lambda timeout=None: False)

    result = client.post("/api/tasks/checkpoint", {"task_id": "t1"}, request_id="stable-id")

    assert result["request_not_sent"] is True
    assert result["outcome_unknown"] is False
    assert result["terminal"] is True
    assert result["retryable"] is False


def test_failed_retry_after_startup_is_reported_as_uncertain(tmp_path, monkeypatch):
    client = _client(tmp_path)
    attempts = []

    def pooled_open(*_args):
        attempts.append(True)
        if len(attempts) == 1:
            raise client_module._TransportFailure(
                ConnectionRefusedError("offline"), request_not_sent=True
            )
        return b"not-json"

    monkeypatch.setattr(client, "_pooled_open", pooled_open)
    monkeypatch.setattr(client, "ensure_server", lambda timeout=None: True)

    result = client.post("/api/tasks/checkpoint", {"task_id": "t1"}, request_id="stable-id")

    assert result["outcome_unknown"] is True
    assert result.get("request_not_sent") is not True
    assert result["retried"] is True


def test_get_non_object_json_stays_a_complete_client_error(tmp_path, monkeypatch):
    client = _client(tmp_path)
    client.auto_start = False
    monkeypatch.setattr(client, "_pooled_open", lambda *_args, **_kwargs: json.dumps([]).encode())

    result = client.get("/health")

    assert result["status_code"] == 502
    assert result["retryable"] is True
    assert result["terminal"] is False


@pytest.mark.parametrize("body", [
    b"not-json", b"[]", b"{}", b'{"success":true}', b'{"ready":true}',
    b'{"success":true,"ready":1}', b'{"success":1,"ready":true}',
    b'{"success":false,"ready":true}', b'{"success":true,"ready":false}',
    b'{"success":true,"ready":true}' + b" " * 65536,
], ids=["invalid", "list", "empty", "no-ready", "no-success", "ready-int",
        "success-int", "failed", "unready", "oversize"])
def test_unconfirmed_http_200_never_authorizes_startup(tmp_path, monkeypatch, body):
    import io
    from contextlib import closing

    with closing(_client(tmp_path)) as client:
        response = io.BytesIO(body)
        response.status = 200
        monkeypatch.setattr(client_module, "urlopen", lambda *args, **kwargs: response)
        monkeypatch.setattr(client_module, "_acquire_start_lock", lambda *_: pytest.fail("unexpected start"))
        assert client.ensure_server(timeout=1) is False
        assert response.closed
        assert client._readiness_local.retryable is False
        assert client._readiness_local.connection_refused is False


def test_online_requires_true_ready_and_success(tmp_path, monkeypatch):
    import io
    from contextlib import closing

    with closing(_client(tmp_path)) as client:
        response = io.BytesIO(b'{"success":true,"ready":true,"retryable":false}')
        response.status = 200
        monkeypatch.setattr(client_module, "urlopen", lambda *args, **kwargs: response)
        assert client._online() is True
        assert response.closed


def test_startup_probe_distinguishes_liveness_from_readiness(tmp_path, monkeypatch):
    import io
    from urllib.error import HTTPError

    client = _client(tmp_path)
    requested_urls = []
    body = io.BytesIO(b"not ready")
    failure = HTTPError(f"{client.base_url}/ready", 503, "not ready", {}, body)

    def not_ready(request, timeout):
        requested_urls.append(request.full_url)
        raise failure

    monkeypatch.setattr(client_module, "urlopen", not_ready)

    assert client._online(timeout=1) is False
    assert requested_urls == [f"{client.base_url}/ready"]
    assert body.closed


def test_ensure_server_stops_polling_terminal_readiness(tmp_path, monkeypatch):
    import io
    from urllib.error import HTTPError

    client = _client(tmp_path)
    client.startup_wait = 5
    client.startup_poll = 0.01
    requested_urls = []

    def terminal_not_ready(request, timeout):
        requested_urls.append(request.full_url)
        raise HTTPError(
            request.full_url, 503, "recovery journal unavailable", {},
            io.BytesIO(json.dumps({
                "ready": False,
                "reason": "recovery_journal_unavailable",
                "retryable": False,
            }).encode("utf-8")),
        )

    monkeypatch.setattr(client_module, "urlopen", terminal_not_ready)

    assert client.ensure_server(timeout=5) is False
    assert requested_urls == [f"{client.base_url}/ready"]
