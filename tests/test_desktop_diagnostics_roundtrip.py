"""Exercise the desktop download and offline import with synthetic support data."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

from local_ai_hub.diagnostics_export import create_diagnostics_archive
from local_ai_hub.diagnostics_import import inspect_archive
from tools.desktop import transfer


def test_desktop_support_download_and_offline_restore(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "sample.log").write_text("Synthetic support event\n", encoding="utf-8")
    with create_diagnostics_archive(state, source_root=tmp_path / "absent", temp_dir=tmp_path) as archive:
        body = archive.path.read_bytes()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                # Consume the request body before closing the Windows socket.
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                if self.path != "/api/diagnostics/export":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Local-AI-Export-Password", archive.password)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                client = SimpleNamespace(_online=lambda **_: True, _http_port=server.server_port,
                                         agent="desktop", config={}, close=lambda: None)
                control = SimpleNamespace(_client=lambda: client)
                destination = tmp_path / "support.zip"
                progress = []
                result = transfer(control, "diagnostics_export",
                                  {"confirmed": True, "file": str(destination)},
                                  progress=lambda *args: progress.append(args))
            finally:
                server.shutdown()
                worker.join(timeout=5)

        assert result["success"]
        assert result["archive_password"] == archive.password
        assert destination.read_bytes() == body
        assert progress[-1] == ("download", len(body), len(body))
        restored = tmp_path / "restored"
        report = inspect_archive(destination, result.pop("archive_password"), destination=restored)
        assert report["files_verified"] > 0
        assert restored.is_dir()
        assert not list(tmp_path.glob("*.partial"))
