import http.client
import io
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pyzipper
import pytest

from local_ai_hub import http_server
from local_ai_hub.diagnostics_export import _archive_identity, create_diagnostics_archive
from local_ai_hub.diagnostics_import import inspect_archive
from local_ai_hub.http_admin import HTTPAdminMixin
from tools import desktop


@pytest.mark.parametrize("archive_exists", [False, True, "replaced"])
def test_unavailable_or_changed_archive_does_not_send_password(tmp_path, monkeypatch, archive_exists):
    closed = []
    archive_path = tmp_path / "missing.zip"
    identity = None
    if archive_exists == "replaced":
        archive_path.write_bytes(b"0123456789")
        identity = _archive_identity(archive_path.stat())
        replacement = tmp_path / "replacement.zip"
        replacement.write_bytes(b"abcdefghij")
        replacement.replace(archive_path)
    elif archive_exists:
        archive_path.write_bytes(b"changed")
        identity = _archive_identity(archive_path.stat())
    export = SimpleNamespace(path=archive_path, password="private", size=10, file_identity=identity,
                             manifest={"included_files": 1}, close=lambda: closed.append(True))
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        logger=logging.getLogger(__name__), export_diagnostics=lambda **_kwargs: export,
    ))

    class Handler(HTTPAdminMixin, BaseHTTPRequestHandler):
        def do_POST(self):
            # Match the real dispatcher: consume the request before closing.
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self._handle_post_diagnostics_export({})

        def _send(self, status, body):
            self.send_response(status)
            self.end_headers()

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = http.client.HTTPConnection(*server.server_address, timeout=10)
        try:
            connection.request("POST", "/api/diagnostics/export", body=b"{}")
            response = connection.getresponse()
            assert response.status == 500
            assert response.getheader("X-Local-AI-Export-Password") is None
            response.read()
        finally:
            connection.close()
            server.shutdown()
            thread.join(timeout=10)
    assert closed == [True]


def test_diagnostics_http_stream_decrypts_only_with_response_password(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    app = SimpleNamespace(
        logger=logging.getLogger(__name__),
        export_diagnostics=lambda cancelled, candidate_export: create_diagnostics_archive(
            state, source_root=tmp_path / "no-source", temp_dir=tmp_path, cancelled=cancelled),
    )
    monkeypatch.setattr(http_server, "APP", app)

    class Handler(HTTPAdminMixin, BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self._handle_post_diagnostics_export({})

        def _common_headers(self):
            pass

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = http.client.HTTPConnection(*server.server_address, timeout=10)
    try:
        connection.request("POST", "/api/diagnostics/export", body=b"{}")
        response = connection.getresponse()
        assert response.status == 200
        assert response.getheader("Cache-Control") == "no-store"
        password = response.getheader("X-Local-AI-Export-Password")
        assert password
        data = response.read()
        assert len(data) == int(response.getheader("Content-Length"))
        assert password.encode("ascii") not in data
        with pyzipper.AESZipFile(io.BytesIO(data)) as archive:
            with pytest.raises(RuntimeError):
                archive.read("manifest.json")
            archive.setpassword(password.encode("ascii"))
            assert archive.read("manifest.json")
            assert all(info.flag_bits & 1 for info in archive.infolist())
        downloaded = tmp_path / "download.zip"
        downloaded.write_bytes(data)
        report = inspect_archive(downloaded, password)
        assert report["files_verified"] >= 2
        assert report["bytes_verified"] > 0
        client = SimpleNamespace(_online=lambda **_: True, _http_port=server.server_port,
                                 agent="test", config={}, close=lambda: None)
        control = SimpleNamespace(_client=lambda: client)
        destination = tmp_path / "desktop-download.zip"
        receipt = desktop.transfer(control, "diagnostics_export", {
            "confirmed": True, "file": str(destination),
        })
        assert receipt["success"] is True
        assert receipt["bytes"] == destination.stat().st_size
        assert inspect_archive(destination, receipt["archive_password"])["files_verified"] >= 2
        assert receipt["archive_password"] != password
    finally:
        connection.close()
        server.shutdown()
        thread.join(timeout=10)
        server.server_close()
    assert not thread.is_alive()
