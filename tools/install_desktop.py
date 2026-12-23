"""Install a built native desktop into an existing trusted Hub installation.

Accepts a local binary or a verified, exact stable release archive. No shell
invocation, service lifecycle action, or system-wide write.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import io
import json
import platform
import re
import zipfile
import os
import plistlib
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from tools.update_transaction import _has_link_component


def _desktop_exec_argument(path: Path) -> str:
    value = str(path)
    if any(char in value for char in "\0\r\n"):
        raise ValueError("Desktop launcher path contains a control character")
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
        .replace("%", "%%")
        .replace(" ", "\\s")
    )
    return f'"{escaped}"'


def _desktop_entry_string(path: Path) -> str:
    value = str(path)
    if any(char in value for char in "\0\r\n"):
        raise ValueError("Desktop entry path contains a control character")
    return value.replace("\\", "\\\\").replace(" ", "\\s")


def linux_launcher_content(target: Path, root: Path) -> str:
    target = target.resolve(strict=True)
    root = root.resolve(strict=True)
    return "\n".join((
        "[Desktop Entry]",
        "Type=Application",
        "Name=Local AI Hub",
        "Comment=Local AI Hub native desktop",
        f"Exec={_desktop_exec_argument(target)}",
        f"TryExec={_desktop_exec_argument(target)}",
        f"Path={_desktop_entry_string(root)}",
        "Terminal=false",
        "StartupNotify=true",
        "Categories=Development;Utility;",
        "X-LocalAIHub-Managed=true",
        f"X-LocalAIHub-InstallRoot={_desktop_entry_string(root)}",
        "",
    ))


def _install_linux_launcher(root: Path, target: Path) -> Path:
    from tools.update_transaction import _has_link_component

    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")).expanduser()
    root = root.resolve(strict=True)
    target = target.resolve(strict=True)
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("Linux desktop binary is outside the installation") from exc
    if not data_home.is_absolute():
        data_home = Path.home() / ".local" / "share"
    applications = data_home / "applications"
    launcher = applications / "com.harfusha.local-ai-hub.desktop"
    if _has_link_component(applications):
        raise ValueError("User application directory contains a link or junction")
    applications.mkdir(parents=True, exist_ok=True)
    if _has_link_component(applications) or _has_link_component(launcher):
        raise ValueError("User application launcher path contains a link or junction")
    if launcher.exists():
        try:
            existing = launcher.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise ValueError("Existing desktop launcher cannot be safely inspected") from exc
        if (
            "X-LocalAIHub-Managed=true" not in existing.splitlines()
            or f"X-LocalAIHub-InstallRoot={_desktop_entry_string(root)}" not in existing.splitlines()
        ):
            raise ValueError(f"Refusing to replace an unrelated desktop launcher: {launcher}")
    content = linux_launcher_content(target, root).encode("utf-8")
    fd, filename = tempfile.mkstemp(prefix=".local-ai-hub-", suffix=".desktop", dir=applications)
    temporary = Path(filename)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        temporary.chmod(0o644)
        os.replace(temporary, launcher)
    finally:
        temporary.unlink(missing_ok=True)
    return launcher


def _macos_owner_matches(metadata: object, root: Path) -> bool:
    return (
        isinstance(metadata, dict)
        and type(metadata.get("format")) is int
        and metadata.get("format") == 1
        and metadata.get("install_root") == str(root.resolve(strict=False))
    )


def _replace_macos_app(root: Path, app: Path, staged: Path, temporary: Path) -> Path:
    owner = app.with_name(app.name + ".local-ai-hub-owner.json")
    from tools.update_transaction import _has_link_component

    if _has_link_component(owner):
        raise ValueError("macOS application ownership record contains a link or junction")
    if owner.exists():
        try:
            metadata = json.loads(owner.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as exc:
            raise ValueError("Existing macOS application ownership record is invalid") from exc
        if not _macos_owner_matches(metadata, root):
            raise ValueError(f"Refusing to replace an unrelated macOS application: {app}")
    elif app.exists():
        raise ValueError(f"Refusing to replace an unrelated macOS application: {app}")

    backup = temporary / "previous.app"
    moved_previous = False
    if app.exists():
        os.replace(app, backup)
        moved_previous = True
    try:
        os.replace(staged, app)
        owner_tmp = temporary / "owner.json"
        owner_tmp.write_text(
            json.dumps({"format": 1, "install_root": str(root.resolve(strict=True))}, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(owner_tmp, owner)
    except OSError:
        if app.exists():
            shutil.rmtree(app, ignore_errors=True)
        if moved_previous:
            os.replace(backup, app)
        raise
    if moved_previous:
        shutil.rmtree(backup)
    return app


def _install_macos_launcher(root: Path, target: Path) -> Path:
    from tools.update_transaction import _has_link_component

    root = root.resolve(strict=True)
    target = target.resolve(strict=True)
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("macOS desktop binary is outside the installation") from exc
    applications = Path.home() / "Applications"
    app = applications / "Local AI Hub.app"
    if _has_link_component(applications):
        raise ValueError("User Applications directory contains a link or junction")
    applications.mkdir(parents=True, exist_ok=True)
    if _has_link_component(applications) or _has_link_component(app):
        raise ValueError("User application bundle path contains a link or junction")
    temporary = Path(tempfile.mkdtemp(prefix=".local-ai-hub-", dir=applications))
    staged = temporary / app.name
    try:
        executable_dir = staged / "Contents" / "MacOS"
        executable_dir.mkdir(parents=True)
        shutil.copy2(target, executable_dir / "local-ai-hub-desktop")
        info = {
            "CFBundleExecutable": "local-ai-hub-desktop",
            "CFBundleIdentifier": "com.harfusha.local-ai-hub",
            "CFBundleName": "Local AI Hub",
            "CFBundlePackageType": "APPL",
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleShortVersionString": target.parent.name,
            "CFBundleVersion": target.parent.name,
            "LSMinimumSystemVersion": "12.0",
        }
        (staged / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info))
        _replace_macos_app(root, app, staged, temporary)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    return app


def _install_verified_macos_release_app(root: Path, raw: bytes) -> Path:
    applications = Path.home() / "Applications"
    app = applications / "Local AI Hub.app"
    from tools.update_transaction import _has_link_component

    if _has_link_component(applications):
        raise ValueError("User Applications directory contains a link or junction")
    applications.mkdir(parents=True, exist_ok=True)
    if _has_link_component(applications) or _has_link_component(app):
        raise ValueError("User application bundle path contains a link or junction")
    temporary = Path(tempfile.mkdtemp(prefix=".local-ai-hub-", dir=applications))
    staged = temporary / app.name
    try:
        archive_path = temporary / "release.zip"
        archive_path.write_bytes(raw)
        try:
            result = subprocess.run(
                ["/usr/bin/ditto", "-x", "-k", str(archive_path), str(temporary)],
                check=False,
                capture_output=True,
                text=True,
                shell=False,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"macOS app extraction failed: {exc}") from exc
        if result.returncode != 0 or _has_link_component(staged) or not staged.is_dir():
            raise OSError(f"macOS app extraction failed: {result.stderr[-1000:]}")
        _verify_macos_app(staged)
        _replace_macos_app(root, app, staged, temporary)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    return app


def _verify_macos_app(app: Path) -> None:
    checks = (
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app)],
        ["/usr/bin/xcrun", "stapler", "validate", str(app)],
        ["/usr/sbin/spctl", "--assess", "--type", "execute", "--verbose=4", str(app)],
    )
    for command in checks:
        try:
            result = subprocess.run(command, check=False, capture_output=True, text=True, shell=False, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"macOS release verification could not run {Path(command[0]).name}: {exc}") from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout)[-1000:]
            raise ValueError(f"macOS release verification failed in {Path(command[0]).name}: {detail}")


class _WindowsGuid(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _windows_guid(value: str) -> _WindowsGuid:
    parsed = UUID(value)
    return _WindowsGuid(
        parsed.time_low,
        parsed.time_mid,
        parsed.time_hi_version,
        (ctypes.c_ubyte * 8).from_buffer_copy(parsed.bytes[8:]),
    )


def _windows_com_method(interface: ctypes.c_void_p, index: int, result, *arguments):
    vtable = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *arguments)(vtable[index])


def _windows_check_hresult(result: int, operation: str) -> None:
    if result < 0:
        raise OSError(f"Windows shortcut {operation} failed (HRESULT 0x{result & 0xFFFFFFFF:08X})")


def _windows_shell_link(path: Path, *, target: Path | None = None, working_directory: Path | None = None) -> Path | None:
    if os.name != "nt":
        raise OSError("Windows Shell Link API is unavailable")
    ole32 = ctypes.OleDLL("ole32")
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    ole32.CoInitializeEx.restype = ctypes.c_long
    init_result = ole32.CoInitializeEx(None, 0x2)
    if init_result < 0 and (init_result & 0xFFFFFFFF) != 0x80010106:
        _windows_check_hresult(init_result, "COM initialization")
    initialized = init_result >= 0
    shell_guid = _windows_guid("00021401-0000-0000-C000-000000000046")
    shell_iid = _windows_guid("000214F9-0000-0000-C000-000000000046")
    persist_iid = _windows_guid("0000010B-0000-0000-C000-000000000046")
    shell = ctypes.c_void_p()
    persist = ctypes.c_void_p()
    try:
        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_WindowsGuid), ctypes.c_void_p, ctypes.c_uint32,
            ctypes.POINTER(_WindowsGuid), ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long
        _windows_check_hresult(
            ole32.CoCreateInstance(
                ctypes.byref(shell_guid), None, 1, ctypes.byref(shell_iid), ctypes.byref(shell)
            ),
            "creation",
        )
        query = _windows_com_method(
            shell, 0, ctypes.c_long, ctypes.POINTER(_WindowsGuid), ctypes.POINTER(ctypes.c_void_p)
        )
        _windows_check_hresult(query(shell, ctypes.byref(persist_iid), ctypes.byref(persist)), "interface query")
        if target is None:
            load = _windows_com_method(persist, 5, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_uint32)
            _windows_check_hresult(load(persist, str(path), 0), "load")
            buffer = ctypes.create_unicode_buffer(32768)
            get_path = _windows_com_method(
                shell, 3, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32
            )
            _windows_check_hresult(get_path(shell, buffer, len(buffer), None, 4), "read target")
            if not buffer.value:
                raise ValueError(f"Windows shortcut has no target: {path}")
            return Path(buffer.value)

        set_path = _windows_com_method(shell, 20, ctypes.c_long, ctypes.c_wchar_p)
        _windows_check_hresult(set_path(shell, str(target.resolve(strict=True))), "set target")
        set_description = _windows_com_method(shell, 7, ctypes.c_long, ctypes.c_wchar_p)
        _windows_check_hresult(set_description(shell, "Local AI Hub native desktop"), "set description")
        set_working_directory = _windows_com_method(shell, 9, ctypes.c_long, ctypes.c_wchar_p)
        _windows_check_hresult(
            set_working_directory(shell, str((working_directory or target.parent).resolve(strict=True))),
            "set working directory",
        )
        save = _windows_com_method(persist, 6, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_int)
        _windows_check_hresult(save(persist, str(path), 1), "save")
        return None
    finally:
        for interface in (persist, shell):
            if interface:
                release = _windows_com_method(interface, 2, ctypes.c_ulong)
                release(interface)
        if initialized:
            ole32.CoUninitialize()


def read_windows_shortcut_target(path: Path) -> Path:
    target = _windows_shell_link(path)
    if target is None or not str(target):
        raise ValueError(f"Windows shortcut has no target: {path}")
    return target


def _checked_windows_shortcut(root: Path, target: Path) -> Path:
    from tools.update_transaction import _has_link_component

    app_data_value = os.environ.get("APPDATA")
    if not app_data_value:
        raise ValueError("Windows roaming AppData is unavailable for the desktop shortcut")
    app_data = Path(app_data_value).expanduser()
    if not app_data.is_absolute():
        raise ValueError("Windows roaming AppData path is not absolute")
    programs = app_data / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    shortcut = programs / "Local AI Hub.lnk"
    if _has_link_component(programs):
        raise ValueError("Windows Start Menu path contains a link or junction")
    if _has_link_component(shortcut):
        raise ValueError("Windows Start Menu shortcut path contains a link or junction")
    if shortcut.exists():
        current_target = read_windows_shortcut_target(shortcut)
        try:
            relative = current_target.resolve(strict=False).relative_to(root.resolve(strict=True))
        except ValueError as exc:
            raise ValueError(f"Refusing to replace an unrelated Windows shortcut: {shortcut}") from exc
        if (
            current_target.name.lower() != target.name.lower()
            or not (relative.parts[:2] == ("bin", "desktop") or relative == Path("bin") / target.name)
        ):
            raise ValueError(f"Refusing to replace an unrelated Windows shortcut: {shortcut}")
    return shortcut


def _install_windows_launcher(root: Path, target: Path) -> Path:
    from tools.update_transaction import _has_link_component

    shortcut = _checked_windows_shortcut(root, target)
    programs = shortcut.parent
    programs.mkdir(parents=True, exist_ok=True)
    if _has_link_component(shortcut):
        raise ValueError("Windows Start Menu shortcut path contains a link or junction")
    fd, filename = tempfile.mkstemp(prefix=".local-ai-hub-", suffix=".lnk", dir=programs)
    os.close(fd)
    temporary = Path(filename)
    try:
        _windows_shell_link(temporary, target=target, working_directory=root)
        if _has_link_component(temporary) or not temporary.is_file():
            raise ValueError("Windows shortcut creation did not produce a regular file")
        os.replace(temporary, shortcut)
    finally:
        temporary.unlink(missing_ok=True)
    return shortcut


def _install_platform_launcher(root: Path, target: Path) -> Path | None:
    system = platform.system()
    if system == "Windows":
        return _install_windows_launcher(root, target)
    if system == "Linux":
        return _install_linux_launcher(root, target)
    if system == "Darwin":
        return _install_macos_launcher(root, target)
    return None


def remove_platform_launcher(root: Path) -> None:
    root = root.resolve(strict=False)
    from tools.desktop_autostart import remove_autostart_for_root

    remove_autostart_for_root(root)
    system = platform.system()
    if system == "Windows":
        app_data = os.environ.get("APPDATA")
        if not app_data:
            return
        shortcut = Path(app_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Local AI Hub.lnk"
        if not shortcut.exists() or _has_link_component(shortcut):
            return
        target = read_windows_shortcut_target(shortcut).resolve(strict=False)
        try:
            relative = target.relative_to(root)
        except ValueError:
            return
        desktop_name = "local-ai-hub-desktop.exe" if os.name == "nt" else "local-ai-hub-desktop"
        if target.name.lower() == desktop_name.lower() and (
            relative.parts[:2] == ("bin", "desktop") or relative == Path("bin") / desktop_name
        ):
            shortcut.unlink()
    elif system == "Linux":
        data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")).expanduser()
        if not data_home.is_absolute():
            data_home = Path.home() / ".local" / "share"
        launcher = data_home / "applications" / "com.harfusha.local-ai-hub.desktop"
        if _has_link_component(launcher) or not launcher.is_file():
            return
        try:
            lines = launcher.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            return
        if "X-LocalAIHub-Managed=true" in lines and f"X-LocalAIHub-InstallRoot={_desktop_entry_string(root)}" in lines:
            launcher.unlink()
    elif system == "Darwin":
        app = Path.home() / "Applications" / "Local AI Hub.app"
        owner = app.with_name(app.name + ".local-ai-hub-owner.json")
        if _has_link_component(app) or _has_link_component(owner):
            return
        try:
            metadata = json.loads(owner.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            return
        if _macos_owner_matches(metadata, root) and app.is_dir():
            shutil.rmtree(app)
            owner.unlink()


def _migrate_unversioned_desktop(root: Path) -> None:
    from tools.update_transaction import _has_link_component

    marker = root / "bin" / "desktop" / ".unversioned-binary-migration-v1"
    if _has_link_component(marker):
        raise ValueError("Desktop migration marker contains a link or junction")
    pending_value = b"local-ai-hub desktop migration v1 pending\n"
    complete_value = b"local-ai-hub desktop migration v1 complete\n"

    def record(value: bytes) -> None:
        fd, filename = tempfile.mkstemp(prefix=".desktop-migration-", dir=marker.parent)
        tmp = Path(filename)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(value)
                output.flush()
                os.fsync(output.fileno())
            os.replace(tmp, marker)
        finally:
            tmp.unlink(missing_ok=True)

    migration_pending = False
    if marker.exists():
        if not marker.is_file() or marker.stat().st_size not in {
            len(pending_value), len(complete_value)
        }:
            raise ValueError("Desktop migration marker is invalid")
        marker_value = marker.read_bytes()
        if marker_value == complete_value:
            return
        if marker_value != pending_value:
            raise ValueError("Desktop migration marker is invalid")
        migration_pending = True

    retired = root / "bin" / ("local-ai-hub-desktop.exe" if os.name == "nt" else "local-ai-hub-desktop")
    if not migration_pending and not retired.exists() and not retired.is_symlink():
        return
    if retired.exists() or retired.is_symlink():
        if not retired.is_file() and not retired.is_symlink():
            raise ValueError("Retired desktop path is not a file")
        if not migration_pending:
            try:
                record(pending_value)
            except OSError as exc:
                raise RuntimeError(
                    f"Versioned desktop installed, but migration could not be prepared; rerun the update: {exc}"
                ) from exc
        try:
            retired.unlink()
        except OSError as exc:
            raise RuntimeError(
                "Update installed the versioned desktop, but the retired binary remains; "
                f"close it or resolve access, then rerun the update: {exc}"
            ) from exc
    elif not migration_pending:
        return
    try:
        record(complete_value)
    except OSError as exc:
        raise RuntimeError(
            "Versioned desktop installed, but migration completion was not recorded; rerun the update: "
            f"{exc}"
        ) from exc


def install(binary: Path, root: Path, expected_sha256: str, *, version: str | None = None,
            install_launcher: bool = True, consume_built_binary: bool = False) -> Path:
    from tools.update_transaction import _has_link_component
    if version is None:
        raise ValueError("A version is required for every desktop installation")
    if _has_link_component(root):
        raise ValueError("Installation root contains a link or junction")
    root = root.resolve(strict=True)
    if not (root / "tools/hubctl.py").is_file() or not (root / "tools/desktop.py").is_file():
        raise ValueError("Choose a trusted Local AI Hub installation containing hubctl.py and desktop.py")
    if len(expected_sha256) != 64 or any(c not in "0123456789abcdefABCDEF" for c in expected_sha256):
        raise ValueError("A valid SHA-256 receipt is required")
    name = "local-ai-hub-desktop.exe" if os.name == "nt" else "local-ai-hub-desktop"
    if binary.name != name or not binary.is_file():
        raise ValueError(f"Choose the built {name} for this operating system")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Invalid installed release version")
    destination_dir = root / "bin" / "desktop" / version
    if _has_link_component(destination_dir):
        raise ValueError("Desktop directory contains a link or junction")
    destination_dir.mkdir(parents=True, exist_ok=True)
    if _has_link_component(destination_dir) or destination_dir.resolve() != destination_dir:
        raise ValueError("Hub bin directory escapes the installation")
    target = destination_dir / name
    if _has_link_component(target):
        raise ValueError("Desktop destination must not be a symbolic link")
    if consume_built_binary:
        # Replace an existing installation without copying the build or touching
        # its launcher, autostart or settings. Cross-device moves must fail.
        expected = root / "desktop" / "target" / "release" / name
        if (_has_link_component(binary) or binary.absolute() != expected
                or not target.is_file() or binary.samefile(target)):
            raise ValueError("Consume requires a distinct local release build and existing installation")
        with binary.open("rb") as source:
            before = os.fstat(source.fileno())
            digest = hashlib.file_digest(source, "sha256").hexdigest()
            after = os.fstat(source.fileno())
        current = binary.stat()
        if (not os.path.samestat(before, after) or not os.path.samestat(after, current)
                or before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns
                or digest != expected_sha256.lower()):
            raise ValueError("Desktop build changed or SHA-256 verification failed")
        os.replace(binary, target)
        return target
    fd, filename = tempfile.mkstemp(prefix=".desktop-install-", dir=destination_dir)
    tmp = Path(filename)
    try:
        with os.fdopen(fd, "wb") as output, binary.open("rb") as source:
            shutil.copyfileobj(source, output, length=1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        with tmp.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != expected_sha256.lower():
            raise ValueError("Desktop SHA-256 verification failed")
        if install_launcher and platform.system() == "Windows":
            _checked_windows_shortcut(root, target)
        if os.name != "nt":
            tmp.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    _migrate_unversioned_desktop(root)
    from tools.desktop_autostart import configure_autostart_for_install

    if install_launcher:
        _install_platform_launcher(root, target)
    configure_autostart_for_install(root, target, register_by_default=install_launcher)
    return target


def platform_asset() -> tuple[str, str, str]:
    system = {"Windows": "Windows", "Darwin": "macOS", "Linux": "Linux"}.get(platform.system())
    machine = platform.machine().lower()
    arch = {"amd64": "X64", "x86_64": "X64", "arm64": "ARM64", "aarch64": "ARM64"}.get(machine)
    if (system, arch) not in {("Linux", "X64"), ("Windows", "X64"), ("macOS", "X64"), ("macOS", "ARM64")}:
        raise ValueError("No official desktop binary for this platform; build from source")
    return system, arch, "local-ai-hub-desktop.exe" if system == "Windows" else "local-ai-hub-desktop"


def verify_archive(raw: bytes, *, version: str, revision: str, system: str, arch: str) -> tuple[dict, bytes]:
    name = "local-ai-hub-desktop.exe" if system == "Windows" else "local-ai-hub-desktop"
    if len(raw) > 64 * 1024 * 1024:
        raise ValueError("Desktop archive exceeds 64 MiB")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        base_entries = {name, "SHA256SUMS", "README.txt", "desktop-receipt.json"}
        auxiliary_limits = {"LICENSE": 128 * 1024, "THIRD-PARTY-NOTICES.txt": 16 * 1024 * 1024,
                            "Cargo.lock": 2 * 1024 * 1024}
        entries = archive.namelist()
        if len(entries) != len(set(entries)) or set(entries) not in (base_entries, base_entries | set(auxiliary_limits)):
            raise ValueError("Unexpected desktop archive entries")
        if any(archive.getinfo(entry).is_dir() for entry in entries):
            raise ValueError("Unexpected desktop archive directory")
        if (archive.getinfo(name).file_size > 32 * 1024 * 1024
                or archive.getinfo("desktop-receipt.json").file_size > 8192
                or archive.getinfo("SHA256SUMS").file_size > 8192
                or archive.getinfo("README.txt").file_size > 64 * 1024):
            raise ValueError("Oversized desktop archive entry")
        receipt = json.loads(archive.read("desktop-receipt.json"))
        if not isinstance(receipt, dict) or any(receipt.get(key) != value for key, value in {
            "hub_version": version, "repository_revision": revision,
            "os": system, "architecture": arch, "binary": name,
        }.items()):
            raise ValueError("Desktop archive provenance mismatch")
        if type(receipt.get("format")) is not int or receipt["format"] != 2:
            raise ValueError("Only desktop archive format 2 is supported")
        expected_entries = base_entries | set(auxiliary_limits)
        if set(entries) != expected_entries:
            raise ValueError("Desktop archive format and entries disagree")
        binary = archive.read(name)
        digest = hashlib.sha256(binary).hexdigest()
        if not binary or receipt.get("sha256") != digest:
            raise ValueError("Desktop binary digest mismatch")
        auxiliary: dict[str, str] = {}
        for entry, limit in auxiliary_limits.items():
            if not 0 < archive.getinfo(entry).file_size <= limit:
                raise ValueError("Missing or oversized desktop license/lock evidence")
            auxiliary[entry] = hashlib.sha256(archive.read(entry)).hexdigest()
        if receipt.get("auxiliary_sha256") != auxiliary:
            raise ValueError("Desktop license/lock evidence digest mismatch")
        checksum_bytes = (f"{digest}  {name}\n" + "".join(
            f"{sha}  {entry}\n" for entry, sha in sorted(auxiliary.items())
        )).encode("utf-8")
        # Compare exact generated checksum lines; no arbitrary extraction.
        if archive.read("SHA256SUMS") != checksum_bytes:
            raise ValueError("Desktop SHA256SUMS disagrees with verified entries")
        return receipt, binary


def install_release(root: Path, version: str, revision: str) -> Path:
    """Fetch exact official stable asset, never an unpinned latest build."""
    from tools.auto_update import REPOSITORY, DOWNLOAD_URL, RECEIPT_NAME, _asset_digest, read_url
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Exact stable version and source revision required")
    system, arch, name = platform_asset()
    tag = "v" + version
    release = json.loads(read_url(f"https://api.github.com/repos/{REPOSITORY}/releases/tags/{tag}", 1024 * 1024))
    if not isinstance(release, dict) or release.get("tag_name") != tag or release.get("draft") is not False or release.get("prerelease") is not False:
        raise ValueError("No matching published stable release")
    assets = release.get("assets")
    receipt = read_url(f"{DOWNLOAD_URL}/{tag}/{RECEIPT_NAME}", 65536)
    if hashlib.sha256(receipt).hexdigest() != _asset_digest(assets, RECEIPT_NAME):
        raise ValueError("Release receipt digest mismatch")
    wheel_receipt = json.loads(receipt)
    if (not isinstance(wheel_receipt, dict) or wheel_receipt.get("repository_revision") != revision or wheel_receipt.get("success") is not True
            or wheel_receipt.get("smoke") != "passed"):
        raise ValueError("Release receipt does not verify the requested source revision")
    asset = f"local-ai-hub-desktop-{system}-{arch}.zip"
    expected = _asset_digest(assets, asset)
    raw = read_url(f"{DOWNLOAD_URL}/{tag}/{asset}", 64 * 1024 * 1024)
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Desktop release archive digest mismatch")
    try:
        metadata, binary = verify_archive(raw, version=version, revision=revision, system=system, arch=arch)
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid desktop release archive") from exc
    app_archive = None
    if system == "macOS":
        app_name = f"local-ai-hub-desktop-{system}-{arch}.app.zip"
        app_digest = _asset_digest(assets, app_name)
        app_archive = read_url(f"{DOWNLOAD_URL}/{tag}/{app_name}", 64 * 1024 * 1024)
        if hashlib.sha256(app_archive).hexdigest() != app_digest:
            raise ValueError("Notarized macOS application archive digest mismatch")
        from tools.verify_desktop_release import _verify_mac_app

        try:
            _verify_mac_app(app_archive, version=version, binary=binary)
        except zipfile.BadZipFile as exc:
            raise ValueError("Invalid notarized macOS application archive") from exc
    with tempfile.TemporaryDirectory(prefix="lah-desktop-release-") as directory:
        path = Path(directory) / name
        path.write_bytes(binary)
        target = install(path, root, metadata["sha256"], version=version,
                         install_launcher=system != "macOS")
    if system == "macOS":
        assert app_archive is not None
        from tools.desktop_autostart import configure_autostart_for_install
        from tools.install_ownership import MANIFEST_NAME

        application = _install_verified_macos_release_app(root, app_archive)
        if (root / MANIFEST_NAME).is_file():
            configure_autostart_for_install(root, target)
        return application
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, nargs="?")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--sha256")
    parser.add_argument("--version")
    parser.add_argument("--revision")
    parser.add_argument("--from-release", action="store_true")
    parser.add_argument("--consume-built-binary", action="store_true",
                        help="Move the verified local release build over the existing desktop; preserve launcher and settings")
    args = parser.parse_args()
    try:
        if args.from_release:
            if args.consume_built_binary:
                parser.error("--consume-built-binary cannot be used with --from-release")
            if args.binary or args.sha256 or not args.version or not args.revision:
                parser.error("Official release install requires --version and --revision, without binary or SHA argument")
            target = install_release(args.root, args.version, args.revision)
        else:
            if args.binary is None or not args.sha256 or not args.version or args.revision:
                parser.error("Local install requires binary, --sha256 and --version")
            target = install(args.binary, args.root, args.sha256, version=args.version,
                             consume_built_binary=args.consume_built_binary)
    except (ValueError, OSError, KeyError, RuntimeError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"Desktop installation failed: {exc}\n")
    print(f"Installed {target}. Run python tools/hubctl.py desktop.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
