"""Archive receipts retain observed transfer identity and explicit recovery state."""
import io
import json
import zipfile
from unittest.mock import MagicMock, patch

import pytest

from tools import desktop


def archive_bytes():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("bundle.json", '{"fixture":true}')
    return output.getvalue()


def import_receipt(tmp_path, response_value, status=200):
    archive = tmp_path / "source.zip"
    archive.write_bytes(archive_bytes())
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.config = {}
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = status
    response.read.return_value = json.dumps(response_value).encode()

    def consume(_method, _path, body, _headers):
        while body.read(65536):
            pass

    connection.request.side_effect = consume
    with patch.object(desktop.http.client, "HTTPConnection", return_value=connection):
        result = desktop.transfer(control, "bundle_import", {
            "confirmed": True, "file": str(archive), "root": str(tmp_path),
        })
    connection.request.assert_called_once()
    connection.close.assert_called_once()
    client.close.assert_called_once()
    return result, archive


@pytest.mark.parametrize("status", [200, 400, 503])
def test_incomplete_import_keeps_failure_recovery_and_exact_attempt_identity(tmp_path, status):
    server = {
        "success": False, "status": "incomplete", "recovery_pending": True,
        "degraded": True, "import_id": "import-observed", "error": "RAG phase failed",
    }
    result, source = import_receipt(tmp_path, server, status)
    assert {key: result[key] for key in server} == server
    assert result["desktop_transfer"] == {
        "operation": "bundle_import", "file": str(source.resolve()),
        "root": str(tmp_path.resolve()), "bytes": source.stat().st_size, "http_status": status,
    }
    assert "files_imported" not in result


def test_import_counts_and_cleanup_warning_are_preserved_without_inventing_counts(tmp_path):
    server = {
        "success": True, "status": "complete", "root": str(tmp_path.resolve()),
        "files_imported": 3, "cards_imported": 0, "cleanup_pending": True,
        "recovery_pending": False, "import_id": "observed-complete",
    }
    result, _ = import_receipt(tmp_path, server)
    assert {key: result[key] for key in server} == server
    assert "rag_chunks_imported" not in result
    assert result["desktop_transfer"]["root"] == result["root"]


def test_agent_state_import_does_not_invent_a_reported_destination_project(tmp_path):
    result, _ = import_receipt(tmp_path, {
        "success": True, "status": "complete", "restored_records": 2,
    })
    assert result["restored_records"] == 2
    assert "root" not in result
    assert result["desktop_transfer"]["root"] == str(tmp_path.resolve())


@pytest.mark.parametrize("response,status", [
    ([], 200), ({"status": "complete"}, 200), ({"success": "true"}, 200),
    ({"success": True}, 400),
])
def test_unconfirmed_import_response_remains_an_unknown_outcome(tmp_path, response, status):
    with pytest.raises(RuntimeError, match="outcome unknown"):
        import_receipt(tmp_path, response, status)


@pytest.mark.parametrize("operation", ["bundle_export", "diagnostics_export"])
def test_saved_archive_receipt_identifies_actual_file_size_and_project_scope(tmp_path, operation):
    payload = archive_bytes()
    destination = tmp_path / "saved.zip"
    control = MagicMock()
    control._client.return_value._online.return_value = True
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 200
    response.getheader.side_effect = lambda key, default="": {
        "Content-Type": "application/zip", "Content-Length": str(len(payload)),
        "X-Local-AI-Export-Password": "diagnostic-password" if operation == "diagnostics_export" else None,
    }.get(key, default)
    response.read.side_effect = [payload, b""]
    with patch.object(desktop.http.client, "HTTPConnection", return_value=connection):
        result = desktop.transfer(control, operation, {
            "confirmed": True, "file": str(destination), "root": str(tmp_path),
        })
    assert result["success"] is True
    assert result["file"] == str(destination.resolve())
    assert result["bytes"] == len(payload)
    assert destination.read_bytes() == payload
    assert result["desktop_transfer"]["operation"] == operation
    assert result["desktop_transfer"]["file"] == result["file"]
    assert result["desktop_transfer"]["bytes"] == len(payload)
    if operation == "bundle_export":
        assert result["desktop_transfer"]["root"] == str(tmp_path.resolve())
        assert "archive_password" not in result
    else:
        assert "root" not in result["desktop_transfer"]
        assert result["archive_password"] == "diagnostic-password"
    connection.request.assert_called_once()
    connection.close.assert_called_once()
    control._client.return_value.close.assert_called_once()


def test_export_rejection_preserves_bounded_server_evidence_without_creating_a_file(tmp_path):
    destination = tmp_path / "rejected.zip"
    control = MagicMock()
    control._client.return_value._online.return_value = True
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 500
    response.getheader.return_value = "application/json; charset=utf-8"
    server = {"success": False, "error": "bundle export unavailable",
              "error_code": "bundle_export_unavailable", "terminal": True, "retryable": False}
    response.read.return_value = json.dumps(server).encode()
    with patch.object(desktop.http.client, "HTTPConnection", return_value=connection):
        result = desktop.transfer(control, "bundle_export", {
            "confirmed": True, "file": str(destination), "root": str(tmp_path),
        })
    assert {key: result[key] for key in server} == server
    assert result["desktop_transfer"]["file"] == str(destination.resolve())
    assert result["desktop_transfer"]["bytes"] == 0
    assert result["desktop_transfer"]["http_status"] == 500
    assert not destination.exists()
    response.read.assert_called_once_with(65_537)
    connection.request.assert_called_once()


def test_oversized_export_error_is_not_treated_as_a_structured_receipt(tmp_path):
    control = MagicMock()
    control._client.return_value._online.return_value = True
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 500
    response.getheader.return_value = "application/json"
    response.read.return_value = b" " * 65_537
    with patch.object(desktop.http.client, "HTTPConnection", return_value=connection):
        with pytest.raises(RuntimeError, match="HTTP 500"):
            desktop.transfer(control, "bundle_export", {
                "confirmed": True, "file": str(tmp_path / "unused.zip"), "root": str(tmp_path),
            })
    connection.request.assert_called_once()
    response.read.assert_called_once_with(65_537)
