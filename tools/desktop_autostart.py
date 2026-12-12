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
        f"Exec={_desktop_exec_argument(executable)} --tray", "Terminal=false",
        "X-LocalAIHub-Managed=true",
        f"X-LocalAIHub-Executable={_desktop_entry_string(executable)}", "",
    )).encode("utf-8")


def _windows_executable(command: str) -> str | None:
    value = command.strip()
    if value.startswith('"'):
        end = value.find('"', 1)
        if end < 0:
            return None
        executable, arguments = value[1:end], value[end + 1 :].strip()
    else:
        executable, _, arguments = value.partition(" ")
        arguments = arguments.strip()
    return executable if executable and arguments in ("", "--tray") else None


def set_autostart(enabled: bool, executable: str | os.PathLike[str]) -> dict[str, object]:
    if type(enabled) is not bool:
        raise ValueError("enabled must be a boolean")
    target = Path(executable).expanduser().resolve(strict=True)
    if not target.is_file():
        raise ValueError("Desktop executable is not a regular file")
    system = platform.system()
    if system == "Windows":
        import winreg

        commands = (
            subprocess.list2cmdline([str(target)]),
            subprocess.list2cmdline([str(target), "--tray"]),
        )
        command = commands[-1]
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, WINDOWS_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
            try:
                current, _ = winreg.QueryValueEx(key, "Local AI Hub")
            except FileNotFoundError:
                current = None
            if enabled:
                if current is not None and current not in commands:
                    raise ValueError("An unrelated startup command already uses the Local AI Hub value")
                winreg.SetValueEx(key, "Local AI Hub", 0, winreg.REG_SZ, command)
            elif current in commands:
                winreg.DeleteValue(key, "Local AI Hub")
            elif current is not None:
                raise ValueError("Refusing to remove an unrelated startup command")
    elif system == "Darwin":
        path = Path.home() / "Library" / "LaunchAgents" / f"{NAME}.plist"
        commands = ([str(target)], [str(target), "--tray"])
        value = {"Label": NAME, "ProgramArguments": list(commands[-1]), "RunAtLoad": True}
        if path.exists():
            try:
                current = plistlib.loads(path.read_bytes())
            except (OSError, plistlib.InvalidFileException, ValueError) as exc:
                raise ValueError("Existing login item cannot be safely inspected") from exc
            if not isinstance(current, dict):
                raise ValueError("Existing login item has an invalid structure")
            owned = current.get("Label") == NAME and current.get("ProgramArguments") in commands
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
        if not config_home.is_absolute():
            return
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
        if not isinstance(value, dict):
            return
        arguments = value.get("ProgramArguments")
        if (
            value.get("Label") == NAME
            and isinstance(arguments, list)
            and arguments
            and isinstance(arguments[0], str)
        ):
            target = Path(arguments[0]).resolve(strict=False)
            if target == root or root in target.parents:
                path.unlink(missing_ok=True)
    elif system == "Windows":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
                command, _ = winreg.QueryValueEx(key, "Local AI Hub")
                if not isinstance(command, str):
                    return
                executable = _windows_executable(command)
                if executable is None:
                    return
                target = Path(executable).resolve(strict=False)
                if target == root or root in target.parents:
                    winreg.DeleteValue(key, "Local AI Hub")
        except OSError:
            return


def refresh_autostart_for_install(
    install_root: str | os.PathLike[str], executable: str | os.PathLike[str]
) -> bool:
    root = Path(install_root).resolve(strict=False)
    target = Path(executable).resolve(strict=True)
    system = platform.system()
    if system == "Linux":
        from tools.install_desktop import _desktop_entry_string
        from tools.update_transaction import _has_link_component

        config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")).expanduser()
        if not config_home.is_absolute():
            return False
        path = config_home / "autostart" / f"{NAME}.desktop"
        if _has_link_component(path) or not path.is_file():
            return False
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as exc:
            raise ValueError("Existing login item cannot be safely inspected") from exc
        owner = next((line.partition("=")[2] for line in lines if line.startswith("X-LocalAIHub-Executable=")), "")
        base = _desktop_entry_string(root).rstrip("/\\")
        if "X-LocalAIHub-Managed=true" not in lines or not (
            owner == base or owner.startswith(base + "/") or owner.startswith(base + "\\\\")
        ):
            return False
        _atomic_write(path, _linux_entry(target), 0o644)
        return True
    if system == "Darwin":
        from tools.update_transaction import _has_link_component

        path = Path.home() / "Library" / "LaunchAgents" / f"{NAME}.plist"
        if _has_link_component(path) or not path.is_file():
            return False
        try:
            value = plistlib.loads(path.read_bytes())
        except (OSError, plistlib.InvalidFileException, ValueError) as exc:
            raise ValueError("Existing login item cannot be safely inspected") from exc
        if not isinstance(value, dict):
            raise ValueError("Existing login item has an invalid structure")
        arguments = value.get("ProgramArguments")
        if (
            value.get("Label") != NAME
            or not isinstance(arguments, list)
            or not arguments
            or not isinstance(arguments[0], str)
            or arguments[1:] not in ([], ["--tray"])
        ):
            return False
        previous = Path(arguments[0]).resolve(strict=False)
        if previous != root and root not in previous.parents:
            return False
        value["ProgramArguments"] = [str(target), "--tray"]
        _atomic_write(path, plistlib.dumps(value))
        return True
    if system == "Windows":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
                command, _ = winreg.QueryValueEx(key, "Local AI Hub")
                if not isinstance(command, str):
                    return False
                executable = _windows_executable(command)
                if executable is None:
                    return False
                previous = Path(executable).resolve(strict=False)
                if previous != root and root not in previous.parents:
                    return False
                winreg.SetValueEx(key, "Local AI Hub", 0, winreg.REG_SZ, subprocess.list2cmdline([str(target), "--tray"]))
                return True
        except FileNotFoundError:
            return False
    return False


def configure_autostart_for_install(
    install_root: Path, executable: Path, *, register_by_default: bool = True,
) -> None:
    """Provision the login item once for a managed desktop, then respect removal."""
    from tools.install_ownership import MANIFEST_NAME, read_install_manifest
    from tools.update_transaction import _has_link_component

    refreshed = refresh_autostart_for_install(install_root, executable)
    if not register_by_default or platform.system() not in {"Windows", "Darwin", "Linux"}:
        return
    if not (install_root / MANIFEST_NAME).exists():
        return
    read_install_manifest(install_root)
    marker = install_root / "bin" / "desktop" / ".login-autostart-configured"
    if _has_link_component(marker) or (marker.exists() and not marker.is_file()):
        raise ValueError("Desktop login setup marker is not a regular file")
    if marker.is_file():
        return
    if not refreshed:
        set_autostart(True, executable)
    _atomic_write(marker, b"1\n")
