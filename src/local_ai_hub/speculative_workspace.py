"""Temporary source snapshots for explicitly requested draft verification."""
from __future__ import annotations

import importlib.util
import os
import shlex
import shutil
import sys
import re
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterator


_EXCLUDED_DIRS = frozenset({
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".local-ai-hub", "dist", "build",
})
SNAPSHOT_EXCLUSIONS = (*sorted(_EXCLUDED_DIRS), ".env", ".env.*", "*.pem", "*.key")
_MAX_FILES = 50_000
_MAX_BYTES = 512 * 1024 * 1024
_MAX_PATCH_BYTES = 1024 * 1024


def snapshot_test_command(command: str, root: Path, framework: str) -> str:
    """Use the project's Python environment when pytest is not activated."""
    if framework != "pytest" or not command.startswith("pytest "):
        return command
    candidates = (
        root / name / executable
        for name in (".venv", "venv")
        for executable in (("Scripts/python.exe",) if os.name == "nt" else ("bin/python",))
    )
    interpreter = next((str(path) for path in candidates if path.is_file()), None)
    if interpreter is None:
        if shutil.which("pytest") or importlib.util.find_spec("pytest") is None:
            return command
        interpreter = sys.executable
    argv = [interpreter, "-m", "pytest"]
    prefix = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
    return prefix + command[len("pytest"):]


class DraftWorkspaceCancelled(Exception):
    """Snapshot preparation was cancelled before test dispatch."""


def _relative_target(value: str) -> str:
    value = value.replace("\\", "/")
    path = PurePosixPath(value)
    if (not value or path.is_absolute() or PureWindowsPath(value).drive
            or any(part in {"", ".", ".."} or part.casefold() == ".git" for part in value.split("/"))
            or chr(0) in value):
        raise ValueError("A repository-relative draft file is required.")
    return path.as_posix()


def _is_link_or_reparse(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


@contextmanager
def draft_workspace(root: str, file_path: str, draft: str, *, cancel_event=None) -> Iterator[tuple[Path, str]]:
    """Copy source locally without modifying the original. This is not an OS sandbox."""
    relative = _relative_target(file_path)
    source = Path(root).resolve(strict=True)
    if not source.is_dir():
        raise ValueError("The project root is not a directory.")
    with tempfile.TemporaryDirectory(prefix="lah-draft-") as temp:
        destination = Path(temp).resolve()
        if destination.is_relative_to(source):
            raise ValueError("The temporary directory must be outside the project.")
        def check_cancelled() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise DraftWorkspaceCancelled()

        check_cancelled()
        count = size = 0
        def walk_error(error: OSError) -> None:
            raise error

        for current, dirs, files in os.walk(source, followlinks=False, onerror=walk_error):
            current_path = Path(current)
            dirs[:] = [name for name in dirs if name not in _EXCLUDED_DIRS]
            for name in dirs:
                if _is_link_or_reparse(current_path / name):
                    raise ValueError("Project contains a linked directory; cannot snapshot safely.")
            target_dir = destination / current_path.relative_to(source)
            target_dir.mkdir(parents=True, exist_ok=True)
            for name in files:
                if name == ".git" or name == ".env" or name.startswith(".env.") or name.lower().endswith((".pem", ".key")):
                    continue
                original = current_path / name
                if _is_link_or_reparse(original):
                    raise ValueError("Project contains a linked file; cannot snapshot safely.")
                info = original.stat()
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError("Project contains a non-regular file.")
                count += 1
                size += info.st_size
                if count > _MAX_FILES or size > _MAX_BYTES:
                    raise ValueError("Project exceeds the temporary snapshot resource limit.")
                target = target_dir / name
                check_cancelled()
                with original.open("rb") as reader, target.open("xb") as writer:
                    opened = os.fstat(reader.fileno())
                    if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                        raise ValueError("Project file changed during snapshot.")
                    copied = 0
                    while chunk := reader.read(1024 * 1024):
                        check_cancelled()
                        copied += len(chunk)
                        if copied > info.st_size:
                            raise ValueError("Project file grew during snapshot.")
                        writer.write(chunk)
                    if copied != info.st_size:
                        raise ValueError("Project file changed during snapshot.")
                if os.name != "nt":
                    target.chmod(stat.S_IMODE(info.st_mode))
                if _is_link_or_reparse(target):
                    raise ValueError("Project file changed to a link during snapshot.")
        check_cancelled()
        target = destination.joinpath(*PurePosixPath(relative).parts)
        if not target.resolve(strict=False).is_relative_to(destination):
            raise ValueError("Draft target escapes the temporary snapshot.")
        text = draft.strip()
        fenced = re.fullmatch(r"\x60\x60\x60[^\n]*\n(.*)\n\x60\x60\x60", text, re.S)
        if fenced:
            text = fenced.group(1)
        if text.startswith(("diff --git ", "--- ")):
            from .work_contracts import _patch_changes
            headers = text.splitlines()
            if any(line.startswith(("rename from ", "rename to ", "copy from ", "copy to ",
                                    "GIT binary patch", "Binary files "))
                   or (line.startswith(("old mode ", "new mode ", "new file mode ", "deleted file mode "))
                       and line.rsplit(" ", 1)[-1] not in {"100644", "100755"})
                   or (line.startswith("index ") and line.rsplit(" ", 1)[-1] in {"120000", "160000"})
                   for line in headers):
                raise ValueError("Draft patches may only change regular file contents.")
            if any(line.startswith("diff --git ") and line != f"diff --git a/{relative} b/{relative}"
                   for line in headers):
                raise ValueError("The draft patch must change only the requested file.")
            paths, _, _ = _patch_changes(text)
            if paths != [relative] or len(text.encode("utf8")) > _MAX_PATCH_BYTES:
                raise ValueError("The draft patch must change only the requested file.")
            patch = (text + "\n").encode("utf8")
            from .process_utils import clean_git_env, hidden_run_kwargs
            try:
                result = subprocess.run(
                    ["git", "apply", "--no-index", "--whitespace=nowarn", "-"],
                    cwd=destination, input=patch, capture_output=True, timeout=15, check=False,
                    env=clean_git_env(extra_env={"GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"}),
                    **hidden_run_kwargs(),
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ValueError("The draft patch could not be applied to the snapshot.") from exc
            if result.returncode:
                raise ValueError("The draft patch does not apply to the snapshot.")
            if target.exists() and _is_link_or_reparse(target):
                raise ValueError("The draft patch produced a linked file.")
            application = "unified_diff"
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text + "\n", encoding="utf8", newline="")
            application = "replace_file"
        yield destination, application
