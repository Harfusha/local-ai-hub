from threading import Event
from types import SimpleNamespace

from local_ai_hub import browser_bridge


def test_headless_failure_does_not_return_browser_stderr(tmp_path, monkeypatch):
    class Proxy:
        def __init__(self, *_args):
            self.server_address = ("127.0.0.1", 12345)
            self.stopping = Event()
            self.denied_requests = 0

        def serve_forever(self):
            pass

        def shutdown(self):
            pass

        def server_close(self):
            pass

    monkeypatch.setattr(browser_bridge, "_LoopbackProxy", Proxy)
    monkeypatch.setattr(browser_bridge, "run_hidden", lambda *_args, **_kwargs: SimpleNamespace(
        returncode=1, stdout=b"", stderr=b"private page URL and token", stdout_truncated=False,
    ))
    result = browser_bridge.BrowserBridge(executable="fixture-chrome", scratch_dir=tmp_path).capture_page(
        "http://localhost:8765/",
    )
    assert result["error_code"] == "browser_capture_failed"
    assert result["stderr_present"] is True
    assert "private page" not in repr(result)
    assert "diagnostic" not in result


def test_capture_failure_never_persists_backend_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setattr(browser_bridge.BrowserBridge, "capture_page", lambda *_args, **_kwargs: {
        "success": False, "error_code": "browser_capture_failed", "diagnostic": "private page data",
    })

    class NoArtifacts:
        def put(self, *_args, **_kwargs):
            raise AssertionError("failed capture must not persist diagnostics")

    result = browser_bridge.capture_browser_page("http://localhost/", artifacts=NoArtifacts(), state_dir=tmp_path)
    assert result["stderr_present"] is True
    assert "private page" not in repr(result)
    assert "diagnostic_artifact_id" not in result
