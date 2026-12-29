"""Verify the lifetime of a desktop receipt against an isolated loopback Hub."""

import json
import logging
import threading
from types import SimpleNamespace
from urllib import request
from urllib.parse import urlsplit

import pyzipper

from local_ai_hub import diagnostics_export
from tests.test_http_route_operation_acceptance import running_http_hub  # noqa: F401
from tools.desktop import transfer


def test_download_password_stays_out_of_persisted_state_and_progress(
    running_http_hub, tmp_path, monkeypatch, caplog
):
    base_url, app = running_http_hub
    package = tmp_path / "synthetic-hub" / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "example.py").write_bytes(b"value = 1\n")
    monkeypatch.setattr(diagnostics_export, "_repository_root", lambda _: package.parents[1])
    toggle = request.Request(
        f"{base_url}/api/config/update",
        data=b'{"settings":{"telemetry.mode":"full"}}',
        headers={"Content-Type": "application/json"},
    )
    with request.urlopen(toggle, timeout=15) as response:
        assert json.load(response)["success"] is True

    closed = threading.Event()
    original_close = diagnostics_export.DiagnosticArchive.close

    def observe_cleanup(archive):
        original_close(archive)
        if not archive.path.parent.exists():
            closed.set()

    monkeypatch.setattr(diagnostics_export.DiagnosticArchive, "close", observe_cleanup)
    client = SimpleNamespace(
        _online=lambda **_: True, _http_port=urlsplit(base_url).port,
        agent="desktop", config={}, close=lambda: None,
    )
    destination = tmp_path / "support.zip"
    progress = []
    with caplog.at_level(logging.INFO):
        receipt = transfer(
            SimpleNamespace(_client=lambda: client), "diagnostics_export",
            {"confirmed": True, "file": str(destination)},
            progress=lambda *args: progress.append(args),
        )
        assert closed.wait(timeout=5)
        assert app.telemetry.flush(5.0)

    assert receipt["success"] is True
    assert progress[-1] == ("download", destination.stat().st_size, destination.stat().st_size)
    password = receipt.pop("archive_password")
    assert password
    assert password not in json.dumps([receipt, progress])
    assert password not in caplog.text
    secret = password.encode("ascii")
    with pyzipper.AESZipFile(destination) as archive:
        archive.setpassword(secret)
        assert archive.read("hub/src/local_ai_hub/example.py") == b"value = 1\n"
        for member in archive.infolist():
            assert secret not in archive.read(member), member.filename

    # Include the saved ZIP, config, SQLite databases, WALs and any sidecars.
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert password not in path.name
            assert secret not in path.read_bytes(), path.relative_to(tmp_path)
