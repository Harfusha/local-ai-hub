import json
from types import SimpleNamespace

import pytest

from local_ai_hub.automation import TargetPolicy
from local_ai_hub.automation_adapters import BrowserMCPAdapter, WinAppAdapter


class Transport:
    def __init__(self, result=None):
        self.result = result or {"url": "http://localhost:8765/", "text": "ok"}
        self.calls = []
        self.closed = False

    def call(self, code, timeout):
        self.calls.append((code, timeout))
        return self.result

    def close(self):
        self.closed = True


def test_browser_uses_fixed_code_and_owned_output_directory(tmp_path):
    transport = Transport()
    backend = BrowserMCPAdapter("isolated", {}, {"url": "http://localhost:8765/"},
                                TargetPolicy(["http://localhost:8765/"]), tmp_path, transport=transport)
    result = backend.execute({"command": "fill", "selector": "#input", "text": "'); throw Error('injected"}, 2)
    assert result["text"] == "ok"
    code = transport.calls[-1][0]
    assert "const request = " in code
    assert "JSON.stringify" in code
    assert "_localHubAutomation" in code
    assert "context.pages()" in code
    backend.close()
    assert transport.closed


def test_browser_unknown_command_and_unscoped_artifact_reject(tmp_path):
    transport = Transport({"artifact_path": str(tmp_path.parent / "foreign.png")})
    backend = BrowserMCPAdapter("isolated", {}, {"url": "http://localhost:8765/"},
                                TargetPolicy(["http://localhost:8765/"]), tmp_path, transport=transport)
    with pytest.raises(ValueError):
        backend.execute({"command": "evaluate", "code": "evil"}, 2)
    with pytest.raises(ValueError):
        backend.execute({"command": "screenshot"}, 2)
    backend.close()


@pytest.mark.parametrize("selector", ["iframe >> internal:control=enter-frame >> body", "xpath=//iframe", "internal:control=enter-frame"])
def test_browser_selector_cannot_enter_an_unowned_frame(tmp_path, selector):
    transport = Transport()
    backend = BrowserMCPAdapter("isolated", {}, {"url": "http://localhost:8765/"}, TargetPolicy(["http://localhost:8765/"]), tmp_path, transport=transport)
    try:
        with pytest.raises(ValueError):
            backend.execute({"command": "click", "selector": selector}, 2)
        assert not transport.calls
    finally:
        backend.close()


def test_desktop_requires_matching_window_executable_and_blocks_browser(tmp_path, monkeypatch):
    clock = SimpleNamespace(monotonic=lambda: 255.9999)
    monkeypatch.setattr('local_ai_hub.automation_adapters.time', clock)
    exe = tmp_path / "app.exe"
    exe.touch()
    config = {"winapp_executable": str(exe), "allowed_applications": {"editor": str(exe)}}
    identity = {"exe": str(exe), "pid": 10, "creation_identity": "one"}
    output = []

    def runner(argv, **kwargs):
        output.append((argv, kwargs))
        return type("Result", (), {"returncode": 0, "stdout": json.dumps({"value": "ok"}), "stdout_truncated": False})()

    backend = WinAppAdapter("desktop", config, {"application": "editor", "window_id": 123},
                            tmp_path, resolver=lambda hwnd: identity.copy(), runner=runner)
    backend.execute({"command": "set_value", "selector": "input", "text": "ordinary value"}, 2)
    assert output[-1][0] == [str(exe), "ui", "set-value", "input", "ordinary value", "-w", "123", "--json"]
    assert 0 < output[-1][1]["timeout"] <= 2
    assert output[-1][1].get("shell", False) is False
    identity["creation_identity"] = "two"
    with pytest.raises(PermissionError):
        backend.execute({"command": "inspect"}, 2)
    assert len(output) == 1
    identity["exe"] = str(tmp_path / "chrome.exe")
    with pytest.raises(PermissionError):
        WinAppAdapter("desktop", config, {"application": "editor", "window_id": 123},
                      tmp_path, resolver=lambda hwnd: identity.copy(), runner=runner)


def test_desktop_rejects_flag_injection_and_physical_input_by_default(tmp_path):
    exe = tmp_path / "app.exe"
    exe.touch()
    backend = WinAppAdapter("desktop", {"winapp_executable": str(exe), "allowed_applications": {"app": str(exe)}},
                            {"application": "app", "window_id": 1}, tmp_path,
                            resolver=lambda hwnd: {"exe": str(exe), "pid": 1, "creation_identity": "one"})
    for request in ({"command": "invoke", "selector": "--on"}, {"command": "press", "key": "WIN+R"},
                    {"command": "evaluate", "code": "evil"}, {"command": "fill", "selector": "field", "text": "x"}):
        with pytest.raises((ValueError, PermissionError)):
            backend.execute(request, 2)


def test_sandbox_resolves_guest_identity_and_never_falls_back_to_host(tmp_path):
    exe = tmp_path / "winapp.exe"
    exe.touch()
    config = {"winapp_executable": str(exe), "sandbox_enabled": True,
              "allowed_sandbox_applications": {"editor": r"C:\Windows\System32\notepad.exe"}}
    calls = []
    def runner(argv, **kwargs):
        calls.append(argv)
        if argv[1:4] == ["target", "exec", "sandbox"]:
            value = {"exe": r"C:\Windows\System32\notepad.exe", "pid": 42, "creation_identity": "one"}
        else:
            value = {"value": "guest value"}
        return type("Result", (), {"returncode": 0, "stdout": json.dumps(value), "stdout_truncated": False})()
    backend = WinAppAdapter("desktop_sandbox", config, {"application": "editor", "window_id": 123}, tmp_path, runner=runner)
    assert backend.execute({"command": "get_value", "selector": "input"}, 3)["value"] == "guest value"
    assert all("sandbox" in argv for argv in calls)
    assert "--on" in calls[2]
    assert calls[2][calls[2].index("--on") + 1] == "sandbox"


@pytest.mark.parametrize("mode,selector,code,expected", [
    ("desktop", "", "TypeInitialization_Type_NoTypeAvailable", True),
    ("desktop", "field", "TypeInitialization_Type_NoTypeAvailable", False),
    ("desktop_sandbox", "", "TypeInitialization_Type_NoTypeAvailable", False),
    ("desktop", "", "window unavailable", False),
])
def test_window_png_recovery_stays_within_original_scope(tmp_path, mode, selector, code, expected):
    exe = tmp_path / "fixture.exe"
    exe.touch()
    config = {"winapp_executable": str(exe), "sandbox_enabled": True,
              "allowed_sandbox_applications": {"app": str(exe)}, "allowed_applications": {"app": str(exe)}}
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        if len(calls) == 1:
            return SimpleNamespace(returncode=1, stdout="", stderr=json.dumps({"error": {
                "code": "internal_error", "message": code, "details": "TypeInitializationException",
            }}))
        assert argv[-2] == "123"
        from pathlib import Path
        Path(argv[-1]).write_bytes(b"fixture")
        return SimpleNamespace(returncode=0, stdout="")

    backend = WinAppAdapter(mode, config, {"application": "app", "window_id": 123}, tmp_path,
                            resolver=lambda hwnd: {"exe": str(exe), "pid": 42}, runner=runner,
                            persist_binary=lambda data, mime: {"size": len(data)})
    request = {"command": "screenshot", "selector": selector}
    if expected:
        assert backend.execute(request, 3)["size"] == 7
        assert len(calls) == 2
    else:
        with pytest.raises(RuntimeError):
            backend.execute(request, 3)
        assert len(calls) == 1
    assert not list(tmp_path.glob("*.png"))


@pytest.mark.parametrize("change_after", [1, 2])
def test_window_capture_discards_output_on_identity_change(tmp_path, change_after):
    from pathlib import Path

    exe = tmp_path / "fixture.exe"
    exe.touch()
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        if len(calls) == 1:
            return SimpleNamespace(returncode=1, stderr=json.dumps({"error": {
                "code": "internal_error", "message": "TypeInitialization_Type_NoTypeAvailable",
                "details": "TypeInitializationException",
            }}))
        Path(argv[-1]).write_bytes(b"discard")
        return SimpleNamespace(returncode=0)

    backend = WinAppAdapter(
        "desktop", {"winapp_executable": str(exe), "allowed_applications": {"app": str(exe)}},
        {"application": "app", "window_id": 123}, tmp_path, runner=runner,
        resolver=lambda hwnd: {"exe": str(exe), "pid": 42, "creation_identity": len(calls) >= change_after},
        persist_binary=lambda *args: pytest.fail("captured a replaced window"),
    )
    with pytest.raises(PermissionError, match="identity changed"):
        backend.execute({"command": "screenshot"}, 3)
    assert len(calls) == change_after
    assert not list(tmp_path.glob("*.png"))


def test_file_artifact_storage_preserves_image_only_contract(tmp_path):
    from local_ai_hub.artifacts import ArtifactStore, ArtifactTransportError
    store = ArtifactStore(tmp_path)
    with pytest.raises(ArtifactTransportError):
        store.put_bytes(b"downloaded", kind="automation-output", mime_type="application/octet-stream")
    identity = store.put_file_bytes(b"downloaded", kind="automation-output")
    assert identity.startswith("art_")
    metadata = store.get_binary(identity)
    assert metadata["success"], metadata
    assert metadata["mime_type"] == "application/octet-stream"
    assert metadata["encoding"] == "base64"
