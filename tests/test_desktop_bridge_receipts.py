"""A lost desktop receipt must not encourage replaying an applied mutation."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tools import desktop


def _bridge(monkeypatch, dispatch, raw=b'{"op":"maintenance","args":{}}'):
    output = io.StringIO()
    monkeypatch.setattr(desktop.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(raw)))
    monkeypatch.setattr(desktop.sys, "stdout", output)
    monkeypatch.setattr(desktop.sys, "argv", ["desktop.py", "--bridge"])
    monkeypatch.setattr(desktop, "dispatch", dispatch)
    assert desktop.main() == 0
    return json.loads(output.getvalue())


@pytest.mark.parametrize("result", [
    {"success": True, "data": {1, 2}},
    {"success": True, "value": float("nan")},
    {"success": True, "data": "x" * 8_000_000},
])
def test_post_dispatch_unreadable_receipt_is_an_unknown_outcome(monkeypatch, result):
    dispatch = MagicMock(return_value=result)
    receipt = _bridge(monkeypatch, dispatch)

    dispatch.assert_called_once()
    assert receipt["ok"] is False
    assert receipt["outcome_unknown"] is True
    assert receipt["do_not_retry"] is True
    assert "inspect" in receipt["error"].lower()


def test_invalid_request_is_rejected_before_dispatch(monkeypatch):
    dispatch = MagicMock()
    receipt = _bridge(monkeypatch, dispatch, raw=b"[]")

    dispatch.assert_not_called()
    assert receipt == {"ok": False, "error": "Request must be an object"}


def test_post_dispatch_receipt_exceeding_serializer_depth_is_unknown(monkeypatch):
    serialize = desktop.json.dumps

    def depth_failure(value, *args, **kwargs):
        if value.get("ok") is True:
            raise RecursionError("serializer depth exceeded")
        return serialize(value, *args, **kwargs)

    monkeypatch.setattr(desktop.json, "dumps", depth_failure)
    receipt = _bridge(monkeypatch, MagicMock(return_value={"success": True}))

    assert receipt["outcome_unknown"] is True
    assert receipt["do_not_retry"] is True


@pytest.mark.parametrize("unknown", [False, True])
def test_checked_post_preserves_server_outcome_knowledge(monkeypatch, unknown):
    control = MagicMock()
    client = control._client.return_value
    client.post.return_value = {"success": False, "error": "operation interrupted", "outcome_unknown": unknown}
    receipt = _bridge(
        monkeypatch,
        lambda *_args, **_kwargs: desktop.checked_post(control, "/api/agent-state/tasks", {}),
    )

    assert receipt["ok"] is False
    assert receipt.get("outcome_unknown", False) is unknown
    assert receipt.get("do_not_retry", False) is unknown
    client.post.assert_called_once()
    client.close.assert_called_once()


@pytest.mark.parametrize("body", [
    b'{"success":false,"outcome_unknown":true,"error":"connection lost"}',
    b'{"success":',
    b'{"unexpected":"receipt"}',
    b"x" * 1_000_001,
], ids=["unknown_outcome", "malformed_json", "missing_receipt", "oversized_receipt"])
def test_knowledge_receipt_failure_preserves_uncertain_write(monkeypatch, body):
    control = MagicMock()
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = body
    monkeypatch.setattr(desktop.http.client, "HTTPConnection", lambda *_args, **_kwargs: connection)

    receipt = _bridge(
        monkeypatch,
        lambda *_args, **_kwargs: desktop.checked_desktop_post(control, "/api/repo/knowledge/manage", {}),
    )

    assert receipt["outcome_unknown"] is True
    assert receipt["do_not_retry"] is True
    connection.request.assert_called_once()
    connection.close.assert_called_once()
    control._client.return_value.close.assert_called_once()


def test_knowledge_transport_failure_after_dispatch_is_unknown(monkeypatch):
    control = MagicMock()
    connection = MagicMock()
    connection.getresponse.side_effect = TimeoutError("response deadline")
    monkeypatch.setattr(desktop.http.client, "HTTPConnection", lambda *_args, **_kwargs: connection)

    receipt = _bridge(
        monkeypatch,
        lambda *_args, **_kwargs: desktop.checked_desktop_post(control, "/api/repo/knowledge/manage", {}),
    )

    assert receipt["outcome_unknown"] is True
    connection.request.assert_called_once()
    connection.close.assert_called_once()


def test_knowledge_decoder_depth_failure_is_unknown(monkeypatch):
    control = MagicMock()
    connection = MagicMock()
    body = b'{"success":true,"knowledge":{}}'
    connection.getresponse.return_value.status = 200
    connection.getresponse.return_value.read.return_value = body
    monkeypatch.setattr(desktop.http.client, "HTTPConnection", lambda *_args, **_kwargs: connection)
    decode = desktop.json.loads

    def depth_failure(value, *args, **kwargs):
        if value == body:
            raise RecursionError("decoder depth exceeded")
        return decode(value, *args, **kwargs)

    monkeypatch.setattr(desktop.json, "loads", depth_failure)
    receipt = _bridge(
        monkeypatch,
        lambda *_args, **_kwargs: desktop.checked_desktop_post(control, "/api/repo/knowledge/manage", {}),
    )

    assert receipt["outcome_unknown"] is True
    assert receipt["do_not_retry"] is True
    connection.request.assert_called_once()


@pytest.mark.parametrize("success, unknown", [(False, False), (True, True)])
def test_knowledge_error_status_preserves_verified_failure_or_unknown_success(monkeypatch, success, unknown):
    control = MagicMock()
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 500
    response.read.return_value = json.dumps({"success": success, "error": "server error"}).encode()
    monkeypatch.setattr(desktop.http.client, "HTTPConnection", lambda *_args, **_kwargs: connection)

    receipt = _bridge(
        monkeypatch,
        lambda *_args, **_kwargs: desktop.checked_desktop_post(control, "/api/repo/knowledge/manage", {}),
    )

    assert receipt["ok"] is False
    assert receipt.get("outcome_unknown", False) is unknown
    assert receipt.get("do_not_retry", False) is unknown
    connection.request.assert_called_once()
    connection.close.assert_called_once()


@pytest.fixture
def bundle_import_transport(tmp_path, monkeypatch):
    archive = tmp_path / "import.zip"
    with zipfile.ZipFile(archive, "w") as stream:
        stream.writestr("payload.txt", "fixture")
    control = MagicMock()
    control._client.return_value.config = {}
    connection = MagicMock()

    def upload(_method, _route, body, _headers):
        while body.read(65536):
            pass

    connection.request.side_effect = upload
    connection.getresponse.return_value.status = 200
    connection.getresponse.return_value.read.return_value = b'{"success":true,"imported":1}'
    monkeypatch.setattr(desktop.http.client, "HTTPConnection", lambda *_args, **_kwargs: connection)
    args = {"root": str(tmp_path), "file": str(archive), "confirmed": True}
    return control, connection, args


@pytest.mark.parametrize("body", [
    b'{"success":',
    b"[]",
    b'{"unexpected":"receipt"}',
    b'{"success":false,"outcome_unknown":true,"error":"interrupted"}',
    b'{"success":true,"outcome_unknown":true}',
    b"x" * 8_000_001,
], ids=[
    "malformed_json", "non_object_json", "missing_success", "unknown_failure",
    "unknown_success", "oversized_response",
])
def test_bundle_import_without_verified_receipt_is_unknown(monkeypatch, bundle_import_transport, body):
    control, connection, args = bundle_import_transport
    connection.getresponse.return_value.read.return_value = body

    receipt = _bridge(
        monkeypatch,
        lambda *_args, **_kwargs: desktop.transfer(control, "bundle_import", args),
    )

    assert receipt["ok"] is False
    assert receipt["outcome_unknown"] is True
    assert receipt["do_not_retry"] is True
    connection.request.assert_called_once()
    connection.close.assert_called_once()
    control._client.return_value.close.assert_called_once()


@pytest.mark.parametrize("failure", ["response_timeout", "response_truncated", "upload_changed", "upload_incomplete", "decoder_depth"])
def test_bundle_import_interrupted_after_dispatch_is_unknown(monkeypatch, bundle_import_transport, failure):
    control, connection, args = bundle_import_transport
    if failure == "response_timeout":
        connection.getresponse.side_effect = TimeoutError("response deadline")
    elif failure == "response_truncated":
        connection.getresponse.return_value.read.side_effect = desktop.http.client.IncompleteRead(b'{"success":')
    elif failure == "upload_changed":
        connection.request.side_effect = RuntimeError("Archive changed during upload")
    elif failure == "upload_incomplete":
        connection.request.side_effect = None  # An upload that did not consume the complete body.
    else:
        decode = desktop.json.loads
        body = connection.getresponse.return_value.read.return_value

        def depth_failure(value, *args, **kwargs):
            if value == body:
                raise RecursionError("decoder depth exceeded")
            return decode(value, *args, **kwargs)

        monkeypatch.setattr(desktop.json, "loads", depth_failure)

    receipt = _bridge(
        monkeypatch,
        lambda *_args, **_kwargs: desktop.transfer(control, "bundle_import", args),
    )

    assert receipt["outcome_unknown"] is True
    assert receipt["do_not_retry"] is True
    connection.request.assert_called_once()
    connection.close.assert_called_once()
    control._client.return_value.close.assert_called_once()


@pytest.mark.parametrize("success", [False, True])
def test_bundle_import_verified_outcome_is_preserved(monkeypatch, bundle_import_transport, success):
    control, connection, args = bundle_import_transport
    result = {"success": success, "imported": 1} if success else {"success": False, "error": "Invalid bundle manifest"}
    connection.getresponse.return_value.status = 200 if success else 400
    connection.getresponse.return_value.read.return_value = json.dumps(result).encode()

    receipt = _bridge(
        monkeypatch,
        lambda *_args, **_kwargs: desktop.transfer(control, "bundle_import", args),
    )

    assert receipt["ok"] is True
    observed = receipt["result"]
    assert {key: observed[key] for key in result} == result
    archive = Path(args["file"]).resolve()
    assert observed["desktop_transfer"] == {
        "operation": "bundle_import",
        "file": str(archive),
        "root": str(Path(args["root"]).resolve()),
        "bytes": archive.stat().st_size,
        "http_status": 200 if success else 400,
    }
    connection.request.assert_called_once()


def test_bundle_import_conflicting_http_receipt_is_unknown(monkeypatch, bundle_import_transport):
    control, connection, args = bundle_import_transport
    connection.getresponse.return_value.status = 500

    receipt = _bridge(
        monkeypatch,
        lambda *_args, **_kwargs: desktop.transfer(control, "bundle_import", args),
    )

    assert receipt["outcome_unknown"] is True
    assert receipt["do_not_retry"] is True


def test_invalid_bundle_is_rejected_before_dispatch(monkeypatch, bundle_import_transport, tmp_path):
    control, connection, args = bundle_import_transport
    (tmp_path / "import.zip").write_bytes(b"invalid archive")

    receipt = _bridge(
        monkeypatch,
        lambda *_args, **_kwargs: desktop.transfer(control, "bundle_import", args),
    )

    assert receipt["ok"] is False
    assert "outcome_unknown" not in receipt
    assert "do_not_retry" not in receipt
    connection.request.assert_not_called()
