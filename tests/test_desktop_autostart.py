from pathlib import Path

import pytest

from tools import desktop_autostart
from tools import desktop


def test_linux_login_entry_is_owned_by_the_exact_executable_and_removable(tmp_path, monkeypatch):
    executable = tmp_path / "Local AI Hub"
    executable.write_bytes(b"binary")
    config = tmp_path / "config"
    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))

    assert desktop_autostart.set_autostart(True, executable)["enabled"] is True
    entry = config / "autostart" / f"{desktop_autostart.NAME}.desktop"
    content = entry.read_text(encoding="utf-8")
    assert "X-LocalAIHub-Managed=true" in content
    from tools.install_desktop import _desktop_entry_string

    assert f"X-LocalAIHub-Executable={_desktop_entry_string(executable)}" in content
    assert desktop_autostart.set_autostart(False, executable)["enabled"] is False
    assert not entry.exists()


def test_linux_login_entry_refuses_to_replace_unowned_content(tmp_path, monkeypatch):
    executable = tmp_path / "desktop"
    executable.write_bytes(b"binary")
    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    entry = tmp_path / "config" / "autostart" / f"{desktop_autostart.NAME}.desktop"
    entry.parent.mkdir(parents=True)
    entry.write_text("[Desktop Entry]\nName=Other app\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unrelated"):
        desktop_autostart.set_autostart(True, executable)
    assert "Other app" in entry.read_text(encoding="utf-8")


def test_desktop_startup_operation_requires_a_boolean_and_uses_the_adapter(monkeypatch, tmp_path):
    from tools.desktop_dispatch import dispatch

    executable = tmp_path / "desktop"
    executable.write_bytes(b"binary")
    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    result = dispatch(desktop, object(), {
        "op": "desktop_autostart",
        "args": {"enabled": True, "executable": str(executable)},
    })
    assert result == {"success": True, "enabled": True}
    with pytest.raises(ValueError, match="boolean"):
        dispatch(desktop, object(), {
            "op": "desktop_autostart",
            "args": {"enabled": "true", "executable": str(executable)},
        })


def test_uninstall_cleanup_removes_only_a_login_entry_pointing_into_the_install(tmp_path, monkeypatch):
    root = tmp_path / "install"
    executable = root / "bin" / "local-ai-hub-desktop"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"binary")
    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    desktop_autostart.set_autostart(True, executable)
    executable.unlink()

    desktop_autostart.remove_autostart_for_root(root)
    assert not (tmp_path / "config" / "autostart" / f"{desktop_autostart.NAME}.desktop").exists()
