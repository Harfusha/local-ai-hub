"""Verify Windows setup receipts against the exact release binary."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat


@contextmanager
def _pin_destination_directory(destination: Path):
    """Keep the verified directory chain stable while copying into it."""
    destination = Path(os.path.abspath(destination))
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class FileInfo(ctypes.Structure):
            _fields_ = [("attributes", wintypes.DWORD), ("creation_low", wintypes.DWORD),
                        ("creation_high", wintypes.DWORD), ("access_low", wintypes.DWORD),
                        ("access_high", wintypes.DWORD), ("write_low", wintypes.DWORD),
                        ("write_high", wintypes.DWORD), ("volume", wintypes.DWORD),
                        ("size_high", wintypes.DWORD), ("size_low", wintypes.DWORD),
                        ("links", wintypes.DWORD), ("index_high", wintypes.DWORD),
                        ("index_low", wintypes.DWORD)]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        open_handle = kernel.CreateFileW
        open_handle.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        open_handle.restype = wintypes.HANDLE
        get_info = kernel.GetFileInformationByHandle
        get_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInfo)]
        get_info.restype = wintypes.BOOL
        close = kernel.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        paths = [Path(destination.anchor)]
        for part in destination.parts[1:]:
            paths.append(paths[-1] / part)
        handles = []
        invalid = ctypes.c_void_p(-1).value
        try:
            for path in paths:
                # Omit FILE_SHARE_DELETE so checked components cannot be renamed.
                handle = open_handle(str(path), 0x80, 0x1 | 0x2, None, 3,
                                     0x02000000 | 0x00200000, None)
                if handle == invalid:
                    raise OSError(ctypes.get_last_error(), f"could not pin destination component: {path}")
                handles.append(handle)
                info = FileInfo()
                if not get_info(handle, ctypes.byref(info)):
                    raise OSError(ctypes.get_last_error(), f"could not inspect destination component: {path}")
                if not info.attributes & 0x10 or info.attributes & 0x400:
                    raise ValueError(f"Windows setup destination contains a link or non-directory: {path}")
            yield None
        finally:
            for handle in reversed(handles):
                close(handle)
        return

    nofollow = getattr(os, "O_NOFOLLOW", None)
    directory = getattr(os, "O_DIRECTORY", None)
    supports_dir_fd = getattr(os, "supports_dir_fd", set())
    if (type(nofollow) is not int or nofollow <= 0 or type(directory) is not int or directory <= 0
            or os.open not in supports_dir_fd or os.stat not in supports_dir_fd
            or os.unlink not in supports_dir_fd):
        raise RuntimeError("destination pinning requires POSIX O_NOFOLLOW, O_DIRECTORY, and dir_fd operations")

    fd = os.open(destination.anchor, os.O_RDONLY | directory)
    try:
        for part in destination.parts[1:]:
            child = os.open(part, os.O_RDONLY | directory | nofollow, dir_fd=fd)
            os.close(fd)
            fd = child
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            raise ValueError("Windows setup destination is not a directory")
        yield fd
    finally:
        os.close(fd)


def _open_regular_at(directory_fd: int, name: str):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError(f"Windows setup release asset is not a regular unlinked file: {name}")
    return os.fdopen(fd, "rb")


def _stat_at(directory_fd: int, name: str):
    return os.stat(name, dir_fd=directory_fd, follow_symlinks=False)


def _exists_at(directory_fd: int, name: str) -> bool:
    try:
        _stat_at(directory_fd, name)
        return True
    except FileNotFoundError:
        return False


def _verify_setup_release_at(directory_fd: int, revision: str) -> None:
    with _open_regular_at(directory_fd, "LocalAIHub-Setup.exe") as binary, \
            _open_regular_at(directory_fd, "windows-setup-signing.json") as signing, \
            _open_regular_at(directory_fd, "windows-setup-acceptance.json") as acceptance:
        receipt = json.loads(signing.read().decode("utf-8-sig"))
        acceptance_bytes = acceptance.read()
        smoke = json.loads(acceptance_bytes.decode("utf-8-sig"))
        if (not revision or not isinstance(smoke, dict) or type(smoke.get("format")) is not int
                or smoke.get("format") != 1 or smoke.get("revision") != revision
                or any(smoke.get(key) != "passed" for key in ("first_install", "repair", "agent_mcp"))):
            raise ValueError("Windows setup acceptance did not pass for this release revision")
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    if (not isinstance(receipt, dict) or type(receipt.get("format")) is not int
            or receipt.get("format") != 1 or receipt.get("status") != "Valid"
            or receipt.get("signed_render_smoke") != "passed"
            or not isinstance(receipt.get("signer"), str) or not receipt["signer"].strip()
            or receipt.get("revision") != revision or receipt.get("sha256") != digest
            or receipt.get("acceptance_sha256") != hashlib.sha256(acceptance_bytes).hexdigest()):
        raise ValueError("Signed Windows setup does not match the release revision or checksum")


def verify_setup_release(artifact: Path, revision: str) -> tuple[Path, Path, Path]:
    binary = artifact / "LocalAIHub-Setup.exe"
    signing = artifact / "windows-setup-signing.json"
    acceptance = artifact / "windows-setup-acceptance.json"
    for path in (binary, signing, acceptance):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)() or not path.is_file():
            raise ValueError(f"Windows setup release asset is not a regular unlinked file: {path.name}")
    receipt = json.loads(signing.read_text(encoding="utf-8-sig"))
    acceptance_bytes = acceptance.read_bytes()
    smoke = json.loads(acceptance_bytes.decode("utf-8-sig"))
    if (not revision or not isinstance(smoke, dict) or type(smoke.get("format")) is not int
            or smoke.get("format") != 1 or smoke.get("revision") != revision
            or any(smoke.get(key) != "passed" for key in ("first_install", "repair", "agent_mcp"))):
        raise ValueError("Windows setup acceptance did not pass for this release revision")
    with binary.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if (not isinstance(receipt, dict) or type(receipt.get("format")) is not int
            or receipt.get("format") != 1 or receipt.get("status") != "Valid"
            or receipt.get("signed_render_smoke") != "passed"
            or not isinstance(receipt.get("signer"), str) or not receipt["signer"].strip()
            or receipt.get("revision") != revision or receipt.get("sha256") != digest
            or receipt.get("acceptance_sha256") != hashlib.sha256(acceptance_bytes).hexdigest()):
        raise ValueError("Signed Windows setup does not match the release revision or checksum")
    return binary, signing, acceptance


def copy_setup_release(artifact: Path, destination: Path, revision: str) -> None:
    """Copy verified assets while pinning destination directory identity."""
    assets = verify_setup_release(artifact, revision)
    destination = Path(os.path.abspath(destination))

    with _pin_destination_directory(destination) as directory_fd:
        names = [asset.name for asset in assets]
        if directory_fd is not None:
            if any(_exists_at(directory_fd, name) for name in names):
                raise ValueError("Windows setup destination already contains release assets")
        else:
            targets = [destination / name for name in names]
            if any(path.exists() or path.is_symlink() for path in targets):
                raise ValueError("Windows setup destination already contains release assets")

        created: list[tuple[str, Path, int, int]] = []
        try:
            for asset, name in zip(assets, names):
                target = destination / name
                if directory_fd is not None:
                    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                                 os.O_NOFOLLOW, 0o666, dir_fd=directory_fd)
                    output = os.fdopen(fd, "wb")
                else:
                    output = target.open("xb")
                with asset.open("rb") as source, output:
                    info = os.fstat(output.fileno())
                    created.append((name, target, info.st_dev, info.st_ino))
                    shutil.copyfileobj(source, output)
            if directory_fd is not None:
                _verify_setup_release_at(directory_fd, revision)
            else:
                verify_setup_release(destination, revision)
        except BaseException as failure:
            for name, target, device, inode in reversed(created):
                try:
                    info = (_stat_at(directory_fd, name) if directory_fd is not None else target.lstat())
                    if info.st_dev == device and info.st_ino == inode and stat.S_ISREG(info.st_mode):
                        if directory_fd is not None:
                            os.unlink(name, dir_fd=directory_fd)
                        else:
                            target.unlink()
                    else:
                        failure.add_note(f"Setup rollback preserved a replacement at {target}")
                except FileNotFoundError:
                    pass
                except OSError as cleanup_error:
                    failure.add_note(f"Setup rollback could not remove {target}: {cleanup_error}")
            raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    copy_setup_release(args.artifact, args.destination, args.revision)


if __name__ == "__main__":
    main()
