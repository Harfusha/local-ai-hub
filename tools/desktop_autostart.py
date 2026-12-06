"""Manage only the current user's Local AI Hub desktop login entry."""
from __future__ import annotations

import os
import plistlib
import platform
import subprocess
import tempfile
from pathlib import Path

NAME = "com.harfusha.local-ai-hub.desktop"
WINDOWS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _atomic_write(path: Path, content: bytes, mode: int = 0o600) -> None:
    from tools.update_transaction import _has_link_component

    if _has_link_component(path.parent):
        raise ValueError("Startup entry parent contains a symbolic link")
    path.parent.mkdir(parents=True, exist_ok=True)
    if _has_link_component(path.parent) or path.is_symlink():
        raise ValueError("Startup entry path contains a symbolic link")
    fd, temporary_name = tempfile.mkstemp(prefix=".local-ai-hub-", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _linux_entry(executable: Path) -> bytes:
    from tools.install_desktop import _desktop_entry_string, _desktop_exec_argument

    return "\n".join((
        "[Desktop Entry]", "Type=Application", "Name=Local AI Hub",
        f"Exec={_desktop_exec_argument(executable)}", "Terminal=false",
        "X-LocalAIHub-Managed=true",
        f"X-LocalAIHub-Executable={_desktop_entry_string(executable)}", "",
    )).encode("utf-8")


def set_autostart(enabled: bool, executable: str | os.PathLike[str]) -> dict[str, object]:
    if type(enabled) is not bool:
        raise ValueError("enabled must be a boolean")
    target = Path(executable).expanduser().resolve(strict=True)
    if not target.is_file():
        raise ValueError("Desktop executable is not a regular file")
    system = platform.system()
    if system == "Windows":
        import winreg

        command = subprocess.list2cmdline([str(target)])
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, WINDOWS_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
            try:
                current, _ = winreg.QueryValueEx(key, "Local AI Hub")
            except FileNotFoundError:
                current = None
            if enabled:
                if current not in (None, command):
                    raise ValueError("An unrelated startup command already uses the Local AI Hub value")
                winreg.SetValueEx(key, "Local AI Hub", 0, winreg.REG_SZ, command)
            elif current == command:
                winreg.DeleteValue(key, "Local AI Hub")
            elif current is not None:
                raise ValueError("Refusing to remove an unrelated startup command")
    elif system == "Darwin":
        path = Path.home() / "Library" / "LaunchAgents" / f"{NAME}.plist"
        value = {"Label": NAME, "ProgramArguments": [str(target)], "RunAtLoad": True}
        if path.exists():
            try:
                current = plistlib.loads(path.read_bytes())
            except (OSError, plistlib.InvalidFileException, ValueError) as exc:
                raise ValueError("Existing login item cannot be safely inspected") from exc
            owned = current.get("Label") == NAME and current.get("ProgramArguments") == [str(target)]
            if not owned:
                raise ValueError("Refusing to replace an unrelated login item")
            if not enabled:
                path.unlink()
                return {"success": True, "enabled": False}
        if enabled:
            _atomic_write(path, plistlib.dumps(value))
    elif system == "Linux":
        from tools.install_desktop import _desktop_entry_string
        from tools.update_transaction import _has_link_component

        config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")).expanduser()
        if not config_home.is_absolute():
            raise ValueError("XDG_CONFIG_HOME must be absolute")
        path = config_home / "autostart" / f"{NAME}.desktop"
        if _has_link_component(path.parent) or path.is_symlink():
            raise ValueError("Startup entry path contains a symbolic link")
        if path.exists():
            try:
                current = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                raise ValueError("Existing login item cannot be safely inspected") from exc
            marker = "X-LocalAIHub-Managed=true" in current.splitlines()
            owner = f"X-LocalAIHub-Executable={_desktop_entry_string(target)}" in current.splitlines()
            if not (marker and owner):
                raise ValueError("Refusing to replace an unrelated login item")
            if not enabled:
                path.unlink()
                return {"success": True, "enabled": False}
        if enabled:
            _atomic_write(path, _linux_entry(target), 0o644)
    else:
        raise ValueError(f"Unsupported startup platform: {system}")
    return {"success": True, "enabled": enabled}


def remove_autostart_for_root(install_root: str | os.PathLike[str]) -> None:
    root = Path(install_root).resolve(strict=False)
    system = platform.system()
    if system == "Linux":
        from tools.install_desktop import _desktop_entry_string
        from tools.update_transaction import _has_link_component

        config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")).expanduser()
        path = config_home / "autostart" / f"{NAME}.desktop"
        if _has_link_component(path) or not path.is_file():
            return
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            return
        owner = next((line.partition("=")[2] for line in lines if line.startswith("X-LocalAIHub-Executable=")), "")
        prefix = _desktop_entry_string(root).rstrip("/\\")
        inside_root = owner == prefix or owner.startswith(prefix + "/") or owner.startswith(prefix + "\\\\")
        if "X-LocalAIHub-Managed=true" in lines and inside_root:
            path.unlink(missing_ok=True)
    elif system == "Darwin":
        from tools.update_transaction import _has_link_component

        path = Path.home() / "Library" / "LaunchAgents" / f"{NAME}.plist"
        if _has_link_component(path) or not path.is_file():
            return
        try:
            value = plistlib.loads(path.read_bytes())
        except (OSError, plistlib.InvalidFileException, ValueError):
            return
        arguments = value.get("ProgramArguments")
        if value.get("Label") == NAME and isinstance(arguments, list) and arguments:
            target = Path(arguments[0]).resolve(strict=False)
            if target == root or root in target.parents:
                path.unlink(missing_ok=True)
    elif system == "Windows":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
                command, _ = winreg.QueryValueEx(key, "Local AI Hub")
                if isinstance(command, str):
                    executable = command[1:-1] if command.startswith('"') and command.endswith('"') else command
                    target = Path(executable).resolve(strict=False)
                    if target == root or root in target.parents:
                        winreg.DeleteValue(key, "Local AI Hub")
        except OSError:
            return
