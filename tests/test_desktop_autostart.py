import plistlib
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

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
    from tools.install_desktop import _desktop_entry_string, _desktop_exec_argument

    assert f"X-LocalAIHub-Executable={_desktop_entry_string(executable)}" in content
    assert f"Exec={_desktop_exec_argument(executable)} --tray" in content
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


def test_macos_login_entry_starts_the_tray_without_opening_the_window(tmp_path, monkeypatch):
    executable = tmp_path / "Local AI Hub.app"
    executable.write_bytes(b"binary")
    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))

    assert desktop_autostart.set_autostart(True, executable)["enabled"] is True
    entry = tmp_path / "Library" / "LaunchAgents" / f"{desktop_autostart.NAME}.plist"
    assert plistlib.loads(entry.read_bytes())["ProgramArguments"] == [str(executable.resolve()), "--tray"]


def test_windows_login_entry_starts_the_tray_without_opening_the_window(tmp_path, monkeypatch):
    executable = tmp_path / "Local AI Hub.exe"
    executable.write_bytes(b"binary")
    current = {"command": None}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    def query_value(_key, _name):
        if current["command"] is None:
            raise FileNotFoundError
        return current["command"], "REG_SZ"

    def set_value(_key, _name, _reserved, _kind, value):
        current["command"] = value

    def delete_value(_key, _name):
        current["command"] = None

    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Windows")
    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(
        HKEY_CURRENT_USER=1,
        KEY_QUERY_VALUE=2,
        KEY_SET_VALUE=4,
        REG_SZ=1,
        CreateKeyEx=lambda *_args: Key(),
        QueryValueEx=query_value,
        SetValueEx=set_value,
        DeleteValue=delete_value,
    ))

    assert desktop_autostart.set_autostart(True, executable)["enabled"] is True
    assert current["command"] == subprocess.list2cmdline([str(executable.resolve()), "--tray"])
    assert desktop_autostart.set_autostart(False, executable)["enabled"] is False
    assert current["command"] is None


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
    from tools.install_desktop import remove_platform_launcher

    root = tmp_path / "install"
    executable = root / "bin" / "local-ai-hub-desktop"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"binary")
    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    desktop_autostart.set_autostart(True, executable)
    executable.unlink()

    remove_platform_launcher(root)
    assert not (tmp_path / "config" / "autostart" / f"{desktop_autostart.NAME}.desktop").exists()


def test_macos_versioned_install_refreshes_only_an_owned_login_item(tmp_path, monkeypatch):
    root = tmp_path / "install"
    target = root / "versions" / "8.2.2" / "Local AI Hub.app"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"new app")
    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    entry = tmp_path / "Library" / "LaunchAgents" / f"{desktop_autostart.NAME}.plist"
    entry.parent.mkdir(parents=True)
    entry.write_bytes(plistlib.dumps({
        "Label": desktop_autostart.NAME,
        "ProgramArguments": [str(root / "versions" / "8.2.1" / "Local AI Hub.app")],
        "RunAtLoad": True,
    }))

    assert desktop_autostart.refresh_autostart_for_install(root, target)
    assert plistlib.loads(entry.read_bytes())["ProgramArguments"] == [str(target.resolve()), "--tray"]


def test_macos_malformed_program_argument_is_preserved(tmp_path, monkeypatch):
    root = tmp_path / "install"
    target = root / "versions" / "8.2.2" / "Local AI Hub.app"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"new app")
    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    entry = tmp_path / "Library" / "LaunchAgents" / f"{desktop_autostart.NAME}.plist"
    entry.parent.mkdir(parents=True)
    original = plistlib.dumps({
        "Label": desktop_autostart.NAME,
        "ProgramArguments": [42],
        "RunAtLoad": True,
    })
    entry.write_bytes(original)

    assert not desktop_autostart.refresh_autostart_for_install(root, target)
    desktop_autostart.remove_autostart_for_root(root)
    assert entry.read_bytes() == original


def test_macos_refresh_preserves_custom_login_arguments(tmp_path, monkeypatch):
    root = tmp_path / "install"
    target = root / "versions" / "8.2.2" / "Local AI Hub.app"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"new app")
    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    entry = tmp_path / "Library" / "LaunchAgents" / f"{desktop_autostart.NAME}.plist"
    entry.parent.mkdir(parents=True)
    original = plistlib.dumps({
        "Label": desktop_autostart.NAME,
        "ProgramArguments": [
            str(root / "versions" / "8.2.1" / "Local AI Hub.app"),
            "--custom-option",
        ],
        "RunAtLoad": True,
    })
    entry.write_bytes(original)

    assert not desktop_autostart.refresh_autostart_for_install(root, target)
    assert entry.read_bytes() == original


def test_windows_versioned_install_refreshes_only_an_owned_login_item(tmp_path, monkeypatch):
    root = tmp_path / "install"
    target = root / "versions" / "8.2.2" / "local-ai-hub-desktop.exe"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"new app")
    current = {"command": subprocess.list2cmdline([str(root / "versions" / "8.2.1" / "local-ai-hub-desktop.exe")])}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def QueryValueEx(self, _key, _name):
            return current["command"], "REG_SZ"

        def SetValueEx(self, _key, _name, _reserved, _kind, value):
            current["command"] = value

    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Windows")
    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(
        HKEY_CURRENT_USER=1,
        KEY_QUERY_VALUE=2,
        KEY_SET_VALUE=4,
        REG_SZ=1,
        OpenKey=lambda *_args: Key(),
        QueryValueEx=lambda _key, _name: (current["command"], "REG_SZ"),
        SetValueEx=lambda _key, _name, _reserved, _kind, value: current.__setitem__("command", value),
    ))

    assert desktop_autostart.refresh_autostart_for_install(root, target)
    assert current["command"] == subprocess.list2cmdline([str(target.resolve()), "--tray"])


def test_linux_install_refresh_ignores_a_relative_config_home(tmp_path, monkeypatch):
    root = tmp_path / "install"
    target = root / "versions" / "8.2.2" / "desktop"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"new app")
    monkeypatch.setattr(desktop_autostart.platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", "config")
    monkeypatch.chdir(tmp_path)
    entry = tmp_path / "config" / "autostart" / f"{desktop_autostart.NAME}.desktop"
    entry.parent.mkdir(parents=True)
    entry.write_text("X-LocalAIHub-Managed=true\n", encoding="utf-8")

    assert not desktop_autostart.refresh_autostart_for_install(root, target)
    assert entry.read_text(encoding="utf-8") == "X-LocalAIHub-Managed=true\n"
