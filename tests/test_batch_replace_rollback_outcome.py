"""Only demonstrably unresolved target rollback marks a batch outcome unknown."""
import io
import json
import pathlib
import time
from urllib.error import HTTPError
from types import SimpleNamespace

import pytest

from local_ai_hub import deterministic_search, http_server
from local_ai_hub.client import HubClient
from local_ai_hub.resilience import RecoveryJournal
from local_ai_hub.http_server import (
    _api_result_http_response,
    _journal_outcome_success,
    _telemetry_http_outcome,
)


@pytest.mark.parametrize(("scenario", "status", "conflict", "unresolved", "final_a", "final_b", "write_count"), [
    ("conflict_unresolved", 409, True, ["a.txt"], b"foreign-a", b"foreign-b", 1),
    ("conflict_rolled_back", 409, True, [], b"oldA", b"foreign-b", 2),
    ("write_partial", 500, False, ["b.txt"], b"oldA", b"partial", 3),
    ("write_rolled_back", 500, False, [], b"oldA", b"oldB", 3),
    ("rollback_failure", 500, False, ["a.txt"], b"newA", b"oldB", 3),
    ("rollback_read_failure", 500, False, ["a.txt"], b"newA", b"oldB", 2),
    ("failed_file_unreadable", 500, False, ["b.txt"], b"oldA", b"oldB", 3),
    ("first_file_conflict", 409, True, [], b"foreign-a", b"oldB", 0),
])
def test_unresolved_rollback_is_distinct_from_confirmed_terminal_result(
        monkeypatch, tmp_path, scenario, status, conflict, unresolved, final_a, final_b, write_count):
    data = {"a.txt": b"oldA", "b.txt": b"oldB"}
    reads = {"a.txt": 0, "b.txt": 0}
    writes = []

    class VirtualPath:
        def __init__(self, value):
            self.path = value.path if isinstance(value, VirtualPath) else pathlib.PurePosixPath(value)

        def __truediv__(self, value):
            return VirtualPath(self.path / value)

        def resolve(self):
            return self

        def is_relative_to(self, other):
            return self.path.is_relative_to(VirtualPath(other).path)

        def relative_to(self, other):
            return self.path.relative_to(VirtualPath(other).path)

        def is_file(self):
            return True

        @property
        def suffix(self):
            return self.path.suffix

        def __str__(self):
            return str(self.path)

        def __hash__(self):
            return hash(self.path)

        def __eq__(self, other):
            return isinstance(other, VirtualPath) and self.path == other.path

        def read_bytes(self):
            name = self.path.name
            reads[name] += 1
            if name == "a.txt" and reads[name] == 2 and scenario == "first_file_conflict":
                data[name] = b"foreign-a"
            if name == "b.txt" and reads[name] == 2 and scenario.startswith("conflict"):
                data[name] = b"foreign-b"
                if scenario == "conflict_unresolved":
                    data["a.txt"] = b"foreign-a"
            if name == "a.txt" and reads[name] == 3 and scenario == "rollback_read_failure":
                raise OSError("synthetic rollback observation unavailable")
            if name == "b.txt" and reads[name] == 3 and scenario == "failed_file_unreadable":
                raise OSError("synthetic failed write observation unavailable")
            return data[name]

        def write_bytes(self, value):
            name = self.path.name
            writes.append((name, value))
            if name == "b.txt" and scenario in {
                "write_partial", "write_rolled_back", "rollback_failure",
                "rollback_read_failure", "failed_file_unreadable",
            }:
                if scenario == "write_partial":
                    data[name] = b"partial"
                raise OSError("synthetic target write failure")
            if name == "a.txt" and value == b"oldA" and scenario == "rollback_failure":
                raise OSError("synthetic rollback write failure")
            data[name] = value
            return len(value)

    monkeypatch.setattr(deterministic_search, "Path", VirtualPath)
    monkeypatch.setattr(deterministic_search, "hidden_run_kwargs", lambda: {})
    monkeypatch.setattr(deterministic_search, "run_hidden", lambda *_a, **_kw: SimpleNamespace(
        returncode=0, stdout=b"", stderr=b"", stdout_truncated=False, stderr_truncated=False,
    ))
    result = deterministic_search.DeterministicSearchMixin.batch_replace(
        SimpleNamespace(_root=lambda x: x), "/virtual",
        [{"path": "a.txt", "old": "oldA", "new": "newA"},
         {"path": "b.txt", "old": "oldB", "new": "newB"}],
    )
    actual_status, body = _api_result_http_response(result)
    assert actual_status == status and body["status_code"] == status
    assert body["success"] is False
    assert body["conflict"] is conflict
    assert body["error_code"] == (
        "batch_replace_concurrent_modification" if conflict else "batch_replace_write_failed"
    )
    assert body["applied"] is (None if unresolved else False)
    assert body["rollback_unconfirmed"] == unresolved
    assert body["terminal"] is True and body["retryable"] is False
    assert "operation_not_started" not in body and "request_not_sent" not in body
    assert data == {"a.txt": final_a, "b.txt": final_b}
    assert len(writes) == write_count
    # In particular, no rollback may overwrite observed concurrent foreign bytes.
    assert not any(name == "b.txt" and value == b"oldB" for name, value in writes)
    if unresolved:
        assert body["outcome_unknown"] is True
        assert _telemetry_http_outcome(status, body, "/api/code/batch_replace") == (
            False, "outcome_unknown", True,
        )
        assert _journal_outcome_success(status, body) is False
    else:
        assert "outcome_unknown" not in body
        assert _telemetry_http_outcome(status, body, "/api/code/batch_replace") == (
            (True, "terminal_client_result", False) if conflict else (False, "http_error", True)
        )
        # Preserve the existing journal terminal receipt/replay contract.
        assert _journal_outcome_success(status, body) is True
    if scenario in {"conflict_unresolved", "write_partial"}:
        _verify_wire_and_same_id_replay(monkeypatch, tmp_path, result, status, unresolved)


def _verify_wire_and_same_id_replay(monkeypatch, tmp_path, result, status, unresolved):
    route = "/api/code/batch_replace"
    request_id = "req_123456789abc"
    payload = {"edits": [{"path": "a.txt", "old": "oldA", "new": "newA"}]}
    responses = []
    statuses = []
    telemetry = SimpleNamespace(record_http=lambda **_kw: None, record_error=lambda *_a, **_kw: None)
    root = tmp_path / "synthetic-journal"

    def handler(journal):
        monkeypatch.setattr(http_server, "APP", SimpleNamespace(
            recovery=journal, telemetry=telemetry, config={"observability": {"exclude_http_paths": []}},
            debug_traces=None, endpoint_stats=None,
        ))
        h = object.__new__(http_server.Handler)
        h.headers = {}
        h.command = "POST"
        h.path = h._request_path = route
        h._request_started = time.perf_counter()
        h._trace_request_id = request_id
        h._trace_id = ""
        h._request_root = ""
        h._telemetry_finished = False
        h._finish_debug_trace = lambda *_a, **_kw: None
        h._close_trace_context = lambda: None
        h._agent = lambda: "codex"
        h.close_connection = False
        h.wfile = SimpleNamespace(write=lambda body: responses.append(body) or len(body))
        h.send_response = statuses.append
        h.send_header = lambda *_a: None
        h.end_headers = lambda: None
        h._common_headers = lambda **_kw: None
        return h

    journal = RecoveryJournal(root)
    try:
        first = handler(journal)
        assert first._claim_recovery(route, payload) is True
        first._send(200, result)
        assert statuses == [status]
        wire = json.loads(responses[0])
        assert wire["outcome_unknown"] is True
        assert wire["applied"] is None and wire["rollback_unconfirmed"] == unresolved
        assert wire["terminal"] is True and wire["retryable"] is False
        assert "operation_not_started" not in wire and "request_not_sent" not in wire
    finally:
        journal.close()

    # Reopen the private synthetic receipt database to test durable, same-ID
    # replay rather than merely the writer's pending completion overlay.
    reopened = RecoveryJournal(root)
    try:
        claim = reopened.begin(request_id, action=route, payload=payload)
        assert claim["claimed"] is False and claim["state"] == "failed"
        assert claim["response"]["outcome_unknown"] is True
        assert claim["response"]["rollback_unconfirmed"] == unresolved
        assert handler(reopened)._claim_recovery(route, payload) is False
        assert statuses == [status, status]
        assert json.loads(responses[1]) == wire
        # The canonical client forbids automatic replay/native fallback on an
        # unknown mutation outcome even though the server attempt has stopped.
        for replay_safe in (False, True):
            received = HubClient._error_response(
                HTTPError("http://synthetic.invalid" + route, status, "synthetic",
                          hdrs=None, fp=io.BytesIO(responses[1])),
                request_id, replay_safe=replay_safe,
            )
            assert received["outcome_unknown"] is True and received["applied"] is None
            assert received["terminal"] is False and received["retryable"] is False
            assert received["rollback_unconfirmed"] == unresolved
    finally:
        reopened.close()
