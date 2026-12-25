"""Keep the managed Python environment recoverable during source setup.

The caller holds the installation lock and stops the old runtime before prepare.
Payload/state rollback must finish before cleanup removes the recovery boundary.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from tools.setup_report import write_install_report
from tools.update_transaction import _has_link_component, has_unexpected_python_link, update_recovery_path


def validate_installed_runtime_identity(install: Path, expected_version: str, identity: Any) -> None:
    """Require the candidate interpreter to import this installation's source."""
    if not isinstance(identity, dict) or identity.get("version") != expected_version:
        raise ValueError("installed Hub version differs from the candidate")
    if not all(isinstance(identity.get(key), str) and identity[key] for key in ("prefix", "module")):
        raise ValueError("installed Hub runtime identity is incomplete")
    prefix = Path(identity["prefix"]).resolve(strict=True)
    module = Path(identity["module"]).resolve(strict=True)
    if prefix != (install / ".venv").resolve(strict=True):
        raise ValueError("installed Hub interpreter belongs to a different environment")
    if module != (install / "src" / "local_ai_hub" / "__init__.py").resolve(strict=True):
        raise ValueError("installed Hub imports a different source tree")


def _directory_identity(path: Path) -> tuple[int, int] | None:
    if _has_link_component(path) or not path.is_dir():
        return None
    info = path.stat()
    return info.st_dev, info.st_ino


def _can_reuse_runtime(venv: Path, python: Path) -> bool:
    metadata = venv / "pyvenv.cfg"
    if _has_link_component(metadata):
        raise ValueError(f"managed runtime metadata contains a link or junction: {metadata}")
    if not python.is_file() or (os.name != "nt" and not os.access(python, os.X_OK)):
        return False
    if not metadata.is_file():
        return False
    try:
        with metadata.open(encoding="utf-8") as stream:
            content = stream.read(64 * 1024 + 1)
    except (OSError, UnicodeError):
        return False
    if len(content) > 64 * 1024:
        return False
    versions = [
        value.strip() for line in content.splitlines()
        for key, separator, value in (line.partition("="),)
        if separator and key.strip() == "version"
    ]
    version = re.fullmatch(r"(\d+)\.(\d+)\.\d+", versions[0]) if len(versions) == 1 else None
    return version is not None and (int(version[1]), int(version[2])) == sys.version_info[:2]


class SetupRuntimeTransaction:
    """Stage at the final venv path so its entrypoint paths remain valid."""

    def __init__(self, install_dir: Path, *, copy_reusable_runtime: bool = True,
                 preserve_runtime_in_place: bool = False):
        self.install = Path(os.path.abspath(install_dir))
        self.copy_reusable_runtime = copy_reusable_runtime
        self._preserve_requested = preserve_runtime_in_place
        self.preserved_runtime = False
        self.venv = self.install / ".venv"
        self._preserved_identity = _directory_identity(self.venv) if preserve_runtime_in_place else None
        self.recovery = update_recovery_path(self.install)
        self.backup = self.recovery / ".venv"
        self.failed = self.recovery / "failed-venv"
        self._original: tuple[int, int] | None = None
        self._recovery_identity: tuple[int, int] | None = None
        self._prepared = False
        self._restored = False
        self._accepted = False
        self._reuse_runtime = False

    @property
    def reused_runtime(self) -> bool:
        return self._reuse_runtime

    def _write_status(self, status: str) -> None:
        write_install_report(self.recovery / "update.json", {
            "operation": "source_setup", "install": str(self.install),
            "status": status, "had_runtime": self._original is not None,
            "reuse_runtime": self._reuse_runtime,
            "preserved_runtime": self.preserved_runtime,
        })

    def _check_recovery(self) -> None:
        if self._recovery_identity is None or _directory_identity(self.recovery) != self._recovery_identity:
            raise RuntimeError(f"runtime recovery directory is missing, replaced or linked: {self.recovery}")

    def _is_restored(self) -> bool:
        if self._original is None:
            return not self.venv.exists() and not _has_link_component(self.venv)
        return _directory_identity(self.venv) == self._original

    def prepare(self) -> None:
        if self._restored or self._accepted:
            raise RuntimeError("runtime transaction has already finished")
        if self._prepared:
            return
        if self._recovery_identity is not None:
            raise RuntimeError(f"runtime preparation was interrupted; restore it before retrying: {self.recovery}")
        if self.install == self.install.parent or _has_link_component(self.venv):
            raise ValueError(f"invalid or linked managed runtime path: {self.venv}")
        for value in (sys.prefix, sys.executable):
            path = Path(os.path.abspath(value))
            if path.is_relative_to(self.venv) or path.resolve().is_relative_to(self.venv):
                raise ValueError("Run setup with an external Python interpreter, outside the managed .venv.")
        if self.recovery.exists() or _has_link_component(self.recovery):
            raise RuntimeError(f"previous update requires recovery before another install: {self.recovery}")
        if self.venv.exists() and not self.venv.is_dir():
            raise ValueError(f"managed runtime is not a directory: {self.venv}")
        python = self.venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if has_unexpected_python_link(self.install, python):
            raise ValueError(f"managed runtime contains an unexpected Python link: {python}")
        self._original = _directory_identity(self.venv)
        compatible = self._original is not None and _can_reuse_runtime(self.venv, python)
        if self._preserve_requested and (not compatible or self._original != self._preserved_identity):
            raise ValueError("verified reusable runtime changed before source update")
        self.preserved_runtime = self._preserve_requested
        self._reuse_runtime = bool(compatible and (self.copy_reusable_runtime or self.preserved_runtime))
        self.recovery.mkdir(parents=True)
        self._recovery_identity = _directory_identity(self.recovery)
        self._write_status("preparing")
        if self._original is not None and not self.preserved_runtime:
            os.replace(self.venv, self.backup)
            if self._reuse_runtime:
                # Preserve stdlib interpreter links in a matching environment.
                # Old or incomplete environments stay backed up while setup
                # creates a fresh venv for its selected Python major/minor.
                shutil.copytree(self.backup, self.venv, symlinks=True)
        self._prepared = True
        self._write_status("prepared")

    def rollback(self) -> tuple[bool, str]:
        if self._accepted:
            return False, "runtime already accepted; rollback refused"
        if self._recovery_identity is None:
            return True, "runtime was not changed"
        try:
            if self._restored:
                if not self._is_restored():
                    raise RuntimeError("restored runtime changed after rollback")
                return True, "previous runtime already restored"
            self._check_recovery()
            if _has_link_component(self.venv) or _has_link_component(self.backup) or _has_link_component(self.failed):
                raise ValueError("runtime rollback paths contain a link or junction")
            if self._original is not None and _directory_identity(self.venv) == self._original:
                # A failed initial rename, or a completed restore interrupted
                # before recording success, leaves the actual original in place.
                pass
            else:
                if self._original is not None and _directory_identity(self.backup) != self._original:
                    raise RuntimeError("original runtime backup is missing or replaced")
                if self._original is None and self.backup.exists():
                    raise RuntimeError("unexpected runtime backup in a fresh installation")
                if self.venv.exists():
                    if self.failed.exists():
                        raise RuntimeError("failed runtime recovery path is already occupied")
                    os.replace(self.venv, self.failed)
                if self._original is not None:
                    os.replace(self.backup, self.venv)
            self._restored = True
            try:
                self._write_status("rolled_back")
            except OSError as exc:
                return True, f"previous runtime restored; recovery journal could not be updated: {exc}"
            return True, "previous runtime restored; payload recovery must finish before cleanup"
        except (OSError, ValueError, RuntimeError, KeyboardInterrupt) as exc:
            return False, f"runtime rollback incomplete; recovery retained at {self.recovery}: {str(exc) or type(exc).__name__}"

    def commit(self) -> tuple[bool, str]:
        if not self._prepared or self._restored:
            return False, "unprepared or restored runtime cannot be committed"
        if self.preserved_runtime and not self._is_restored():
            return False, "preserved runtime identity changed; acceptance refused"
        self._accepted = True
        try:
            if not self.recovery.exists() and not _has_link_component(self.recovery):
                return True, "accepted runtime recovery already removed"
            self._check_recovery()
            self._write_status("committed")
        except (OSError, ValueError, RuntimeError, KeyboardInterrupt) as exc:
            return False, f"runtime accepted; recovery retained at {self.recovery}: {str(exc) or type(exc).__name__}"
        return self.cleanup()

    def cleanup(self) -> tuple[bool, str]:
        if self._recovery_identity is None:
            return True, "runtime recovery was not created"
        if not self._restored and not self._accepted:
            return False, "runtime recovery cannot be removed before acceptance or confirmed rollback"
        try:
            if self._restored and not self._is_restored():
                raise RuntimeError("restored runtime changed before recovery cleanup")
            if not self.recovery.exists() and not _has_link_component(self.recovery):
                return True, "runtime recovery already removed"
            self._check_recovery()
            shutil.rmtree(self.recovery)
            return True, "runtime recovery removed"
        except (OSError, ValueError, RuntimeError, KeyboardInterrupt) as exc:
            return False, f"runtime recovery retained at {self.recovery}: {str(exc) or type(exc).__name__}"
