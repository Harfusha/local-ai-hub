"""Staged, rollback-capable replacement of the managed install payload."""

from __future__ import annotations

import fnmatch
import hashlib
import importlib.util
import ipaddress
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, Callable
from urllib.parse import urlsplit

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
REQUIRED_PAYLOAD_DIRECTORIES = ("src", "skills", "tools", "plugins")
PAYLOAD_DIRECTORIES = (*REQUIRED_PAYLOAD_DIRECTORIES, "desktop", "browser_bridge", "docs")
PAYLOAD_IGNORED = ("__pycache__", "*.pyc", ".pytest_cache", "target", "fixtures")
PAYLOAD_FILES = (
    "requirements-core.txt", "requirements-token-economy.txt", "requirements-local-nlp.txt", "requirements-local-nlp-onnx.txt", "requirements-openvino.txt",
    "requirements-laya-runtime.txt", "requirements-laya-openvino.txt", "requirements-ast-index.txt", "requirements-performance.txt", "requirements-profiling.txt",
    "defaults.toml", "config.toml.example", "pyproject.toml", "MANIFEST.in",
    "README.md", "FEATURES.md", "AGENTS.md", "LICENSE", "CHANGELOG.md", "THIRD_PARTY.md",
    "RELEASE.json", "CONTRIBUTING.md", "SECURITY.md", "install.ps1", "install.sh",
)
# Reports written by the retired web-dashboard updater contain no operator settings.
# Move them into the update backup atomically, then discard them after activation.
RETIRED_INSTALL_FILES = ("auto-update-dashboard.json",)
_LEGACY_RELEASE_ASSETS = Path(__file__).with_name("legacy_release_assets.json")
_RELEASE_ASSET_BASELINE = ".local-ai-hub-release-assets.json"
_INSTALL_OWNERSHIP = ".local-ai-hub-install-ownership.json"
_ASSET_DIRS = ("skills", "plugins")


def _install_ownership_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "local_ai_hub_update_install_ownership", Path(__file__).with_name("install_ownership.py")
    )
    if spec is None or spec.loader is None:
        raise ImportError("could not load install_ownership.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def legacy_dashboard_manifests(install_dir: Path) -> tuple[tuple[str, ...], dict[str, str]]:
    """Select only manifests whose contents identify the retired Hub dashboard."""
    retired: list[str] = []
    digests: dict[str, str] = {}
    for name in ("package.json", "package-lock.json", "tsconfig.json"):
        path = install_dir / name
        if path.is_symlink() or not path.is_file():
            continue
        try:
            content = path.read_bytes()
            manifest = json.loads(content)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if name in {"package.json", "package-lock.json"}:
            package = manifest
            if name == "package-lock.json":
                packages = manifest.get("packages") if isinstance(manifest, dict) else None
                package = packages.get("", {}) if isinstance(packages, dict) else {}
            if name == "package.json":
                scripts = manifest.get("scripts", {}) if isinstance(manifest, dict) else {}
                matches = (
                    isinstance(package, dict)
                    and package.get("name") == "local-ai-hub-frontend"
                    and "dashboard" in str(package.get("description", "")).lower()
                    and isinstance(scripts, dict)
                    and "tools/build_dashboard.mjs" in str(scripts.get("build", ""))
                )
            else:
                dependencies = package.get("devDependencies", {}) if isinstance(package, dict) else {}
                matches = (
                    isinstance(manifest, dict)
                    and manifest.get("name") == "local-ai-hub-frontend"
                    and isinstance(package, dict)
                    and package.get("name") == "local-ai-hub-frontend"
                    and isinstance(dependencies, dict)
                    and dependencies.get("typescript") == "5.7.2"
                )
        else:
            options = manifest.get("compilerOptions", {}) if isinstance(manifest, dict) else {}
            includes = manifest.get("include", []) if isinstance(manifest, dict) else []
            matches = (
                isinstance(options, dict)
                and isinstance(includes, list)
                and options.get("rootDir") == "src/local_ai_hub/ui_static"
                and "src/local_ai_hub/ui_static/**/*.ts" in includes
            )
        if matches:
            retired.append(name)
            digests[name] = hashlib.sha256(content).hexdigest()
    return tuple(retired), digests


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def _has_link_component(path: Path) -> bool:
    """Check the lexical path and every existing ancestor without resolving it."""
    absolute = Path(os.path.abspath(os.fspath(path)))
    return any(_is_link(component) for component in (absolute, *absolute.parents))


def update_recovery_path(install_dir: Path) -> Path:
    from local_ai_hub.install_update_guard import update_recovery_path as shared_path

    return shared_path(install_dir)


def _write_transaction_status(stage: Path, install_dir: Path, status: str) -> None:
    # Import lazily: setup.py also loads this module directly before adding the
    # source checkout to sys.path.
    from tools.setup_report import write_install_report

    write_install_report(stage / "transaction.json", {
        "install": str(install_dir.absolute()), "status": status,
    })


@contextmanager
def installation_update_lock(
    install_dir: Path, *, timeout: float = 2,
    archive_incomplete_recovery: bool = False,
    recovery_archive_preflight: Callable[[], None] | None = None,
):
    # Setup loads this sibling module before adding the current source
    # package to sys.path. Resolve the common guard only on entry.
    from local_ai_hub.install_update_guard import installation_update_lock as shared_lock

    with shared_lock(
        install_dir, timeout=timeout,
        archive_incomplete_recovery=archive_incomplete_recovery,
        recovery_archive_preflight=recovery_archive_preflight,
    ) as archived:
        yield archived

def _tree_digest(root: Path, ignored: tuple[str, ...] = ()) -> str:
    digest = hashlib.sha256()
    paths = (
        path for path in root.rglob("*")
        if not any(fnmatch.fnmatch(part, pattern) for part in path.relative_to(root).parts for pattern in ignored)
    )
    for path in sorted(paths, key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        if _is_link(path):
            raise ValueError(f"update payload contains a link: {path}")
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            digest.update(b"D\0" + relative + b"\0")
        elif stat.S_ISREG(info.st_mode):
            digest.update(b"F\0" + relative + b"\0")
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            digest.update(b"\0")
        else:
            raise ValueError(f"update payload contains an unsupported file: {path}")
    return digest.hexdigest()


def _staging_differences(source: Path, staged: Path, ignored: tuple[str, ...]) -> list[str]:
    """Return bounded relative paths whose current bytes differ from the stage."""
    def inventory(root: Path) -> dict[str, str]:
        found = {}
        for directory, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [name for name in dirs if not any(fnmatch.fnmatch(name, p) for p in ignored)]
            for name in (*dirs, *files):
                if any(fnmatch.fnmatch(name, p) for p in ignored):
                    continue
                path = Path(directory) / name
                relative = path.relative_to(root).as_posix()
                found[relative] = ("link" if _is_link(path) else
                                   "directory" if path.is_dir() else _file_digest(path))
        return found

    left, right = inventory(source), inventory(staged)
    return sorted(key for key in left.keys() | right.keys() if left.get(key) != right.get(key))[:8]


def _file_digest(path: Path) -> str:
    if _is_link(path) or not path.is_file():
        raise ValueError(f"update payload is not a regular file: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_release_asset_marker(install_dir: Path) -> bytes | None:
    path = install_dir / _RELEASE_ASSET_BASELINE
    if _has_link_component(path):
        raise ValueError("bundled asset baseline contains a link; update refused")
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError("bundled asset baseline is not a regular file; update refused")
    with path.open("rb") as stream:
        data = stream.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError("bundled asset baseline exceeds the supported size; update refused")
    return data


def _read_install_ownership_marker(install_dir: Path) -> tuple[bytes | None, dict[str, Any] | None]:
    path = install_dir / _INSTALL_OWNERSHIP
    if _has_link_component(path):
        raise ValueError("install ownership marker contains a link; update refused")
    if not path.exists():
        return None, None
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size > 1_000_000:
        raise ValueError("install ownership marker is not a bounded regular file")
    data = path.read_bytes()
    ownership = _install_ownership_module().read_install_manifest(install_dir)
    return data, ownership


def _release_asset_digests(install_dir: Path, marker: bytes | None) -> dict[str, str]:
    if marker is not None:
        document = json.loads(marker)
    else:
        project = install_dir / "pyproject.toml"
        if _has_link_component(project):
            return {}
        try:
            version = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["version"]
        except (OSError, ValueError, KeyError, TypeError):
            return {}
        if not isinstance(version, str):
            return {}
        legacy = json.loads(_LEGACY_RELEASE_ASSETS.read_bytes())
        document = {"schema_version": 1, **legacy["releases"].get(version, {"files": {}})}
    files = document.get("files") if isinstance(document, dict) else None
    if (not isinstance(files, dict) or type(document.get("schema_version")) is not int
            or document["schema_version"] != 1):
        raise ValueError("bundled asset baseline is invalid; update refused")
    for name, digest in files.items():
        path = PurePosixPath(name)
        if (len(path.parts) < 2 or path.parts[0] not in _ASSET_DIRS
                or path.as_posix() != name or ".." in path.parts or "\\" in name
                or not isinstance(digest, str) or re.fullmatch(r"[a-f0-9]{64}", digest) is None):
            raise ValueError("bundled asset baseline contains an invalid entry; update refused")
    if marker is None:
        lf_files = document.get("lf_files", {})
        if not isinstance(lf_files, dict):
            raise ValueError("bundled asset baseline is invalid; update refused")
        for name, digest in lf_files.items():
            if name not in files or not isinstance(digest, str) or re.fullmatch(r"[a-f0-9]{64}", digest) is None:
                raise ValueError("bundled asset baseline contains an invalid entry; update refused")
            path = install_dir.joinpath(*PurePosixPath(name).parts)
            if not _has_link_component(path) and path.is_file() and _file_digest(path) == digest:
                files[name] = digest
    return files


def _bundled_asset_paths(root: Path) -> Iterator[Path]:
    for dirname in _ASSET_DIRS:
        yield from (path for path in (root / dirname).rglob("*") if path.is_file())


def _preserve_skills_plugins_payload(
    install_dir: Path, payload_root: Path, *, incoming_verified: bool,
    release_baseline: dict[str, str],
    checked_replacements: dict[str, str],
    legacy_preimages: dict[str, bytes] | None = None,
) -> bool:
    """Preserve managed and extra files without overwriting unowned data."""
    legacy_digests: dict[str, str] = {}
    if legacy_preimages:
        # The update caller has proved the exact retired Codex writer. Recheck
        # only that pair against the staged verified release before replacing
        # either file; other generated and unowned conflicts still fail.
        from local_ai_hub.generated_assets import validate_payload_replacement
        validate_payload_replacement(
            install_dir, payload_root, tuple(_ASSET_DIRS),
            incoming_verified=incoming_verified, legacy_preimages=legacy_preimages,
        )
        legacy_digests = {name: hashlib.sha256(content).hexdigest() for name, content in legacy_preimages.items()}
    manifest_path = install_dir / "generated" / "capability-generation.json"
    if _has_link_component(manifest_path):
        raise ValueError("managed generation manifest contains a link; payload update refused")
    managed_files: set[str] = set()
    preserved = False

    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("managed generation manifest is unreadable; payload update refused") from exc
        files = manifest.get("files") if isinstance(manifest, dict) else None
        identity = {
            "generator_contract": manifest.get("generator_contract") if isinstance(manifest, dict) else None,
            "capability_generation": manifest.get("capability_generation") if isinstance(manifest, dict) else None,
            "files": files,
        }
        expected_id = hashlib.sha256(
            (json.dumps(identity, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        ).hexdigest()
        if (not isinstance(manifest, dict) or manifest.get("schema_version") != 1
                or not isinstance(files, dict) or manifest.get("generation_id") != expected_id):
            raise ValueError("managed generation manifest is invalid; payload update refused")

        for name, digest in files.items():
            relative = PurePosixPath(name) if isinstance(name, str) else PurePosixPath(".")
            if (not isinstance(name, str) or not name or "\\" in name
                    or relative.is_absolute() or ".." in relative.parts or not relative.parts
                    or not isinstance(digest, str) or len(digest) != 64
                    or any(char not in "0123456789abcdef" for char in digest)):
                raise ValueError("managed generation manifest is invalid; payload update refused")
            if relative.parts[0] not in _ASSET_DIRS:
                continue
            current = install_dir.joinpath(*relative.parts)
            if _has_link_component(current) or not current.is_file():
                raise ValueError(f"managed generated file is missing or linked: {name}; payload update refused")
            staged = payload_root.joinpath(*relative.parts)
            managed_files.add(relative.as_posix())
            current_digest = _file_digest(current)
            if incoming_verified and staged.is_file():
                # The manifest proves the installed bytes belong to the old
                # generated snapshot. Keep the newly verified shipped asset in
                # the staged payload; edited generated bytes remain a conflict.
                if current_digest == digest:
                    continue
                if legacy_digests.get(name) == current_digest:
                    checked_replacements[name] = current_digest
                    continue
                if current.read_bytes() != staged.read_bytes():
                    raise ValueError(f"managed generated file was edited: {name}; payload update refused")
                continue
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(current, staged)
            preserved = True

    # These trees are replaced wholesale. Preserve unowned additions and
    # same-path data when provenance does not prove that the installed bytes
    # belong to the incoming release.
    for root_name in _ASSET_DIRS:
        installed_root = install_dir / root_name
        staged_root = payload_root / root_name
        if _has_link_component(installed_root):
            raise ValueError(f"existing {root_name} data contains a link; payload update refused")
        if not installed_root.exists():
            continue
        if not installed_root.is_dir():
            raise ValueError(f"existing {root_name} data is not a directory; payload update refused")
        directories: list[Path] = []
        files_to_check: list[Path] = []
        pending = [installed_root]
        while pending:
            directory = pending.pop()
            for path in directory.iterdir():
                if _has_link_component(path):
                    raise ValueError(f"existing {root_name} data contains a link; payload update refused")
                if path.is_dir():
                    directories.append(path)
                    pending.append(path)
                elif path.is_file():
                    files_to_check.append(path)
                else:
                    raise ValueError(f"existing {root_name} data contains an unsupported file; payload update refused")
        for directory in sorted(directories, key=lambda path: len(path.parts)):
            relative_parts = directory.relative_to(installed_root).parts
            staged_directory = staged_root.joinpath(*relative_parts)
            if _has_link_component(staged_directory):
                raise ValueError(f"incoming {root_name} path contains a link; payload update refused")
            if staged_directory.exists() and not staged_directory.is_dir():
                raise ValueError(f"incoming {root_name} path conflicts with existing directory; payload update refused")
            if not staged_directory.exists():
                staged_directory.mkdir(parents=True)
                preserved = True
        for current in files_to_check:
            relative_parts = current.relative_to(installed_root).parts
            relative = PurePosixPath(root_name, *relative_parts).as_posix()
            if relative in managed_files:
                continue
            staged = staged_root.joinpath(*relative_parts)
            if _has_link_component(staged):
                raise ValueError(f"incoming {root_name} path contains a link; payload update refused")
            if staged.exists():
                if not staged.is_file():
                    raise ValueError(f"incoming {root_name} path conflicts with existing file; payload update refused")
                current_digest = _file_digest(current)
                if (current_digest != _file_digest(staged)
                        and release_baseline.get(relative) != current_digest
                        and legacy_digests.get(relative) != current_digest):
                    raise ValueError(
                        f"unowned {relative} differs from incoming payload and has no recorded old-release baseline; "
                        "update refused to protect existing data"
                    )
                if incoming_verified:
                    checked_replacements[relative] = current_digest
                continue
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(current, staged)
            preserved = True
    return preserved


def has_unexpected_python_link(install_dir: Path, python: Path) -> bool:
    if os.name == "nt" or not python.is_symlink() or python != install_dir / ".venv/bin/python":
        return _has_link_component(python)
    # A stdlib POSIX venv normally links to its recorded base interpreter.
    settings = install_dir / ".venv/pyvenv.cfg"
    if _has_link_component(python.parent) or _has_link_component(settings):
        return True
    try:
        with settings.open(encoding="utf-8") as stream:
            lines = stream.read(64 * 1024).splitlines()
        for line in lines:
            key, _, value = line.partition("=")
            if key.strip() == "executable":
                executable = Path(value.strip())
                return not executable.is_absolute() or executable.resolve(strict=True) != python.resolve(strict=True)
    except (OSError, ValueError):
        return True
    return True


def _installed_ollama_url(python: Path, config_path: Path, env: dict[str, str]) -> str | None:
    """Read the old installed controller's effective route without starting work."""
    script = (
        "import json,sys; from local_ai_hub.config import load_config; "
        "config=load_config(sys.argv[1], probe_hardware=False); "
        "server=config.get('server'); "
        "print(json.dumps(server.get('ollama_url') if isinstance(server,dict) else None))"
    )
    try:
        result = subprocess.run(
            [str(python), "-I", "-B", "-c", script, str(config_path)],
            check=False, capture_output=True, text=True, timeout=10, env=env,
        )
        output = result.stdout
        if type(result.returncode) is not int or result.returncode != 0 or not isinstance(output, str) or len(output) > 4096:
            return None
        value = json.loads(output)
        return value if isinstance(value, str) and value.strip() else None
    except Exception:
        return None


def _ollama_listener_snapshot(raw_url: str | None) -> dict[str, object]:
    """Prove the configured loopback Ollama listener PID and OS process identity."""
    try:
        from local_ai_hub.process_utils import find_listening_pid, process_identity

        if not isinstance(raw_url, str) or not raw_url.strip():
            return {"scope": "unknown", "listener_pid": None, "identity": None}
        parsed = urlsplit(raw_url)
        host = (parsed.hostname or "").casefold()
        port = parsed.port if parsed.port is not None else 11434
        try:
            loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        if parsed.scheme not in {"http", "https"} or not loopback or not 1 <= port <= 65535:
            return {"scope": "external_or_unknown", "listener_pid": None, "identity": None}
        try:
            connection = socket.create_connection((host, port), timeout=0.5)
        except OSError as exc:
            if isinstance(exc, ConnectionRefusedError) or getattr(exc, "winerror", None) == 10061:
                return {"scope": "loopback", "listener_state": "absent", "listener_pid": None, "identity": None}
            return {"scope": "loopback", "listener_state": "unknown", "listener_pid": None, "identity": None}
        connection.close()
        pid = find_listening_pid(port)
        identity = process_identity(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None
        if not isinstance(identity, dict):
            return {"scope": "loopback", "listener_state": "present", "listener_pid": pid, "identity": None}
        required = ("pid", "creation_identity", "creation_identity_type", "executable")
        if (
            identity.get("pid") != pid
            or any(identity.get(key) in (None, "") for key in required[1:])
            or not isinstance(identity.get("creation_identity_type"), str)
            or not isinstance(identity.get("executable"), str)
        ):
            return {"scope": "loopback", "listener_state": "present", "listener_pid": pid, "identity": None}
        return {
            "scope": "loopback",
            "listener_state": "present",
            "listener_pid": pid,
            "identity": {key: identity[key] for key in required},
        }
    except Exception:
        return {"scope": "loopback", "listener_state": "unknown", "listener_pid": None, "identity": None}


def _ollama_snapshot_proven(snapshot: Any) -> bool:
    if not isinstance(snapshot, dict) or snapshot.get("scope") != "loopback":
        return False
    state = snapshot.get("listener_state")
    pid = snapshot.get("listener_pid")
    identity = snapshot.get("identity")
    if state == "absent":
        return pid is None and identity is None
    if state != "present" or not isinstance(pid, int) or isinstance(pid, bool) or not isinstance(identity, dict):
        return False
    required = ("pid", "creation_identity", "creation_identity_type", "executable")
    return (
        all(identity.get(key) not in (None, "") for key in required)
        and identity.get("pid") == pid
        and isinstance(identity.get("creation_identity_type"), str)
        and isinstance(identity.get("executable"), str)
    )


def _ollama_preservation_receipt(before: dict[str, object], after: dict[str, object]) -> dict[str, object]:
    status = "unverified"
    if _ollama_snapshot_proven(before) and _ollama_snapshot_proven(after):
        if before.get("listener_state") == after.get("listener_state") == "absent":
            status = "absent"
        elif (
            before.get("listener_state") == after.get("listener_state") == "present"
            and before.get("listener_pid") == after.get("listener_pid")
            and before.get("identity") == after.get("identity")
        ):
            status = "same_process"
        elif before.get("listener_state") == after.get("listener_state") == "present":
            status = "replacement"
    return {
        "domain": "local-ai-hub.ollama-preservation.v1",
        "status": status,
        "verified": status in {"absent", "same_process"},
        "before": before,
        "after": after,
        "ownership": "not_inferred_from_parent_process",
    }


def _valid_ollama_preservation_receipt(receipt: Any) -> bool:
    if not isinstance(receipt, dict) or receipt.get("domain") != "local-ai-hub.ollama-preservation.v1":
        return False
    if receipt.get("verified") is not True or receipt.get("ownership") != "not_inferred_from_parent_process":
        return False
    before = receipt.get("before")
    after = receipt.get("after")
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    if before.get("scope") != "loopback" or after.get("scope") != "loopback":
        return False
    before_pid, after_pid = before.get("listener_pid"), after.get("listener_pid")
    before_identity, after_identity = before.get("identity"), after.get("identity")
    status = receipt.get("status")
    if status == "absent":
        return (
            before.get("listener_state") == after.get("listener_state") == "absent"
            and before_pid is None and after_pid is None
            and before_identity is None and after_identity is None
        )
    if (
        status != "same_process"
        or before.get("listener_state") != "present"
        or after.get("listener_state") != "present"
        or not isinstance(before_identity, dict)
        or not isinstance(after_identity, dict)
    ):
        return False
    required = ("pid", "creation_identity", "creation_identity_type", "executable")
    if any(key not in before_identity or before_identity.get(key) in (None, "") for key in required):
        return False
    return (
        before_pid == after_pid == before_identity.get("pid")
        and before_identity == after_identity
    )


def stop_existing_runtime(
    install_dir: Path,
    python: Path,
    service_script: Path,
    runner: Callable[..., Any],
    *,
    env: dict[str, str] | None = None,
    leave_managed_ollama_running: bool = False,
) -> tuple[bool, str]:
    """Require an observed successful stop whenever managed runtime files exist."""
    runtime_present = any(
        path.exists() or _is_link(path)
        for path in (install_dir / "src", install_dir / "tools", install_dir / ".venv")
    )
    if not runtime_present:
        return True, "no existing managed runtime"
    installed_config = install_dir / "config.toml"
    if (
        _has_link_component(install_dir) or has_unexpected_python_link(install_dir, python)
        or _has_link_component(service_script) or _has_link_component(installed_config)
    ):
        return False, "existing runtime paths contain a link or junction; stop refused"
    if not installed_config.is_file():
        return False, "existing runtime has no regular installed config.toml; stop refused"
    if not python.is_file() or not service_script.is_file():
        return False, "existing runtime cannot be stopped with its managed Python and service script"
    stop_env = os.environ.copy() if env is None else dict(env)
    stop_env["LOCAL_AI_CONFIG"] = str(installed_config)
    parent_receipt: dict[str, object] | None = None
    if leave_managed_ollama_running:
        raw_ollama_url = _installed_ollama_url(python, installed_config, stop_env)
        if raw_ollama_url is None:
            return False, "managed runtime stop refused: installed Ollama route is unknown"
        before = _ollama_listener_snapshot(raw_ollama_url)
        if not _ollama_snapshot_proven(before):
            return False, "managed runtime stop refused: Ollama pre-stop listener identity is unknown"
    try:
        command = [str(python), str(service_script), "stop"]
        if leave_managed_ollama_running:
            command.append("--leave-managed-ollama-running")
        result = runner(command, check=False, timeout=45, env=stop_env, capture=True)
        if leave_managed_ollama_running:
            after = _ollama_listener_snapshot(raw_ollama_url)
            parent_receipt = _ollama_preservation_receipt(before, after)
    except Exception as exc:
        return False, f"managed runtime stop failed: {exc}"
    if leave_managed_ollama_running and not _valid_ollama_preservation_receipt(parent_receipt):
        status = parent_receipt.get("status") if isinstance(parent_receipt, dict) else "unverified"
        return False, f"managed runtime stop rejected: independent Ollama listener proof failed ({status})"
    returncode = getattr(result, "returncode", None)
    if type(returncode) is int and returncode == 0:
        if leave_managed_ollama_running:
            output = getattr(result, "stdout", None)
            report: Any = None
            if isinstance(output, (str, bytes)) and len(output) <= 64 * 1024:
                try:
                    report = json.loads(output)
                except (ValueError, UnicodeError, RecursionError):
                    report = None
            receipt = report.get("ollama_preservation") if isinstance(report, dict) else None
            if receipt is not None and (
                not _valid_ollama_preservation_receipt(receipt) or receipt != parent_receipt
            ):
                return False, "managed runtime stop rejected: service receipt conflicts with independent listener proof"
            assert parent_receipt is not None
            return True, f"managed runtime stop confirmed; independent Ollama preservation verified ({parent_receipt['status']})"
        return True, "managed runtime stop confirmed"

    # Headless installs have no systemd/launchd registration. The service CLI
    # deliberately reports that missing manager separately from its observed
    # process shutdown. Accept only that exact, complete result; a timeout,
    # failed disable marker or any unverified process remains a stop failure.
    output = getattr(result, "stdout", None)
    report: Any = None
    if type(returncode) is int and returncode == 1 and isinstance(output, (str, bytes)) and len(output) <= 64 * 1024:
        try:
            report = json.loads(output)
        except (ValueError, UnicodeError, RecursionError):
            pass
    if isinstance(report, dict):
        manager = report.get("service_manager")
        absent_managers = {
            "systemctl": "managed_user_unit_not_installed",
            "launchctl": "managed_launch_agent_not_installed",
        }
        backend = manager.get("backend") if isinstance(manager, dict) else None
        reason = absent_managers.get(backend) if isinstance(backend, str) else None
        if (
            reason is not None
            and manager.get("reason") == reason
            and manager.get("supported") is False
            and manager.get("success") is False
            and manager.get("timed_out") is False
            and manager.get("returncode") is None
            and report.get("success") is False
            and all(report.get(key) is True for key in (
                "stopped", "supervisor_stopped", "hub_stopped", "managed_ollama_stopped",
            ))
            and "port_listener_pid" in report and report["port_listener_pid"] is None
            and report.get("errors") == [reason]
            and (not leave_managed_ollama_running or parent_receipt is not None)
        ):
            suffix = (
                f"; independent Ollama preservation verified ({parent_receipt['status']})"
                if leave_managed_ollama_running and parent_receipt is not None else ""
            )
            return True, f"managed runtime stop confirmed; {backend} registration was not installed{suffix}"
    detail = f"managed runtime stop was not confirmed (exit={returncode!r})"
    errors = report.get("errors") if isinstance(report, dict) else None
    if isinstance(errors, list) and errors and all(isinstance(error, str) for error in errors):
        detail += ": " + ", ".join(error[:200] for error in errors[:8])
    else:
        stderr = getattr(result, "stderr", None)
        if isinstance(stderr, str) and stderr.strip():
            detail += ": " + stderr.strip()[:1000]
    return False, detail


def replace_install_payload(
    source_root: Path,
    install_dir: Path,
    config_source: Path,
    file_names: tuple[str, ...],
    *,
    runtime_config_source: Path | None = None,
    retired_files: tuple[str, ...] = (),
    retired_file_digests: dict[str, str] | None = None,
    incoming_verified: bool = False,
    legacy_preimages: dict[str, bytes] | None = None,
    ignored: tuple[str, ...] = PAYLOAD_IGNORED,
    before_commit: Callable[[], tuple[bool, str]] | None = None,
    after_swap: Callable[[], tuple[bool, str]] | None = None,
    before_rollback: Callable[[], tuple[bool, str]] | None = None,
    after_rollback: Callable[[], None] | None = None,
) -> tuple[bool, str]:
    """Stage and verify payload, then swap with rollback on failure.

    The caller owns runtime quiescence. Production setup supplies ``before_commit``
    to confirm a stop and ``after_swap`` for state migration while backups remain
    available; a failed post-swap step rolls back the install payload. A caller
    that starts the new runtime can require a confirmed stop before rollback.
    """
    if _has_link_component(install_dir):
        return False, f"install path contains a link or junction; update refused: {install_dir}"
    if _has_link_component(source_root):
        return False, f"source path contains a link or junction; update refused: {source_root}"
    if _has_link_component(config_source):
        return False, f"config source path contains a link or junction: {config_source}"
    if not config_source.is_file():
        return False, f"required update config source is missing or not a regular file: {config_source}"
    if runtime_config_source is not None and (
        _has_link_component(runtime_config_source) or not runtime_config_source.is_file()
    ):
        return False, f"runtime config source is not a regular unlinked file: {runtime_config_source}"
    entries: list[tuple[Path, Path, bool]] = []
    # Include shipped assets and recovery guides. Core directories are mandatory;
    # optional trees are copied when present, and malformed entries are validated.
    directories = tuple(
        name for name in PAYLOAD_DIRECTORIES
        if name in REQUIRED_PAYLOAD_DIRECTORIES or (source_root / name).exists() or _is_link(source_root / name)
    )
    for name in directories:
        source, target = source_root / name, install_dir / name
        if source.resolve() != target.resolve():
            entries.append((source, target, True))
    for name in file_names:
        if not isinstance(name, str) or not name or name in {".", ".."} or any(
            char in name for char in ("/", "\\", ":")
        ):
            return False, f"unsafe update payload filename rejected: {name!r}"
        source, target = source_root / name, install_dir / name
        if _is_link(source) or not source.is_file():
            return False, f"required update payload file is missing or linked: {source}"
        if source.resolve() != target.resolve():
            entries.append((source, target, False))
    if config_source.is_file():
        target = install_dir / "config.toml"
        if config_source.resolve() != target.resolve():
            entries.append((config_source, target, False))
    if runtime_config_source is not None:
        target = install_dir / "config.runtime.toml"
        if runtime_config_source.resolve() != target.resolve():
            entries.append((runtime_config_source, target, False))

    # Ownership and baseline files are generated only by the transaction.
    # Never accept them as caller-supplied payload or retirement targets.
    protected_names = {os.path.normcase(name) for name in (
        ".venv", "state", "models", ".local-ai-hub-skill-ownership.json",
        _RELEASE_ASSET_BASELINE, _INSTALL_OWNERSHIP,
    )}
    for source, target, is_tree in entries:
        if target.parent != install_dir or os.path.normcase(target.name) in protected_names:
            return False, f"unsafe update target rejected: {target}"
        if _is_link(target):
            return False, f"update target is a link; update refused: {target}"
        if not source.exists() or _is_link(source):
            return False, f"update source is missing or a link: {source}"
        if is_tree and not source.is_dir():
            return False, f"update source is not a directory: {source}"
        if not is_tree and not source.is_file():
            return False, f"update source is not a file: {source}"
    if any(Path(name).name != name or name in {".", ".."} for name in retired_files):
        return False, "unsafe retired install filename rejected"
    if any(os.path.normcase(name) in protected_names for name in retired_files):
        return False, "protected retired install target rejected"
    retired_file_digests = retired_file_digests or {}
    if (not set(retired_file_digests).issubset(retired_files)
            or any(not isinstance(digest, str) or len(digest) != 64
                   or any(char not in "0123456789abcdef" for char in digest)
                   for digest in retired_file_digests.values())):
        return False, "invalid retired install digest contract"
    # A target may occur only once across replacements and retirements. Reusing
    # its backup name would overwrite the original during a failed swap.
    target_names = [os.path.normcase(target.name) for _source, target, _tree in entries]
    target_names.extend(os.path.normcase(name) for name in retired_files)
    if len(target_names) != len(set(target_names)):
        return False, "duplicate install target rejected before staging"
    retired_targets = [install_dir / name for name in retired_files]
    if any(_is_link(target) for target in retired_targets):
        return False, "retired install target is a link; update refused"
    if any(target.exists() and not stat.S_ISREG(target.lstat().st_mode) for target in retired_targets):
        return False, "retired install target is not a regular file; update refused"
    try:
        source_digests = {
            source: _tree_digest(source, ignored) if is_tree else _file_digest(source)
            for source, _target, is_tree in entries
        }
    except (OSError, ValueError) as exc:
        return False, f"update source verification failed before staging: {exc}"

    stage_root: Path | None = None
    try:
        install_dir.parent.mkdir(parents=True, exist_ok=True)
        stage_root = Path(tempfile.mkdtemp(prefix=f".{install_dir.name}.update-stage-", dir=install_dir.parent))
        payload_root, backup_root = stage_root / "payload", stage_root / "backup"
        payload_root.mkdir()
        backup_root.mkdir()
        _write_transaction_status(stage_root, install_dir, "staging")
    except OSError as exc:
        if stage_root is not None:
            shutil.rmtree(stage_root, ignore_errors=True)
        return False, f"could not create update staging area; install unchanged: {exc}"
    if stage_root is None:
        return False, "could not create update staging area; install unchanged"
    moved_old: list[tuple[Path, Path]] = []
    moved_new: list[tuple[Path, Path, str, bool]] = []
    install_dir_created = False
    commit_complete = False
    stop_detail = ""
    runtime_stopped = False
    activation_started = False
    retain_stage = False
    retired_removed: list[str] = []
    try:
        for source, target, is_tree in entries:
            staged = payload_root / target.name
            if is_tree:
                shutil.copytree(source, staged, ignore=shutil.ignore_patterns(*ignored), symlinks=False)
                if _tree_digest(source, ignored) != source_digests[source]:
                    differences = _staging_differences(source, staged, ignored)
                    raise OSError(f"staged directory verification failed (source changed during staging): {source}; "
                                  f"current differences: {differences}")
                if source_digests[source] != _tree_digest(staged, ignored):
                    raise OSError(f"staged directory verification failed (staged copy differs): {source}")
            else:
                shutil.copy2(source, staged)
                if source_digests[source] != _file_digest(source):
                    raise OSError(f"source changed during staging: {source}")
                if source_digests[source] != _file_digest(staged):
                    raise OSError(f"staged file verification failed: {source}")

        replaced_asset_roots = {target.name for _, target, is_tree in entries if is_tree and target.name in _ASSET_DIRS}
        records_release_assets = incoming_verified and bool(replaced_asset_roots)
        marker = _read_release_asset_marker(install_dir) if records_release_assets else None
        ownership_marker, ownership = (
            _read_install_ownership_marker(install_dir) if records_release_assets else (None, None)
        )
        if records_release_assets and ownership is not None:
            anchored_digest = ownership.get("release_assets_sha256")
            if ((marker is None and anchored_digest is not None)
                    or (marker is not None and anchored_digest is not None
                        and anchored_digest != hashlib.sha256(marker).hexdigest())):
                raise ValueError("release asset baseline anchor mismatch; preserve files for manual recovery")
        release_baseline = _release_asset_digests(install_dir, marker) if records_release_assets else {}
        shipped_assets = (
            {path.relative_to(payload_root).as_posix(): _file_digest(path)
             for path in _bundled_asset_paths(payload_root)}
            if records_release_assets else {}
        )
        checked_replacements: dict[str, str] = {}
        if _preserve_skills_plugins_payload(
            install_dir, payload_root, incoming_verified=incoming_verified,
            release_baseline=release_baseline, checked_replacements=checked_replacements,
            legacy_preimages=legacy_preimages,
        ):
            for source, _target, is_tree in entries:
                if is_tree and source.name in _ASSET_DIRS:
                    source_digests[source] = _tree_digest(payload_root / source.name, ignored)

        if records_release_assets:
            # Record only files whose staged bytes still match the incoming release.
            files = {
                name: digest for name, digest in release_baseline.items()
                if name.split("/", 1)[0] not in replaced_asset_roots
            }
            files.update({
                name: digest for name, digest in shipped_assets.items()
                if _file_digest(payload_root / name) == digest
            })
            baseline_path = payload_root / _RELEASE_ASSET_BASELINE
            baseline = json.dumps({"schema_version": 1, "files": files}, sort_keys=True, indent=2)
            baseline_path.write_text(baseline + "\n", encoding="utf-8")
            source_digests[baseline_path] = _file_digest(baseline_path)
            entries.append((baseline_path, install_dir / _RELEASE_ASSET_BASELINE, False))
            ownership_path = payload_root / _INSTALL_OWNERSHIP
            ownership_image = _install_ownership_module().build_release_asset_anchor_manifest(
                install_dir, source_digests[baseline_path],
            )
            ownership_path.write_text(
                json.dumps(ownership_image, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                encoding="utf-8", newline="\n",
            )
            source_digests[ownership_path] = _file_digest(ownership_path)
            entries.append((ownership_path, install_dir / _INSTALL_OWNERSHIP, False))

        # A killed process must leave an identifiable recovery boundary before
        # stopping the service or moving the first live file.
        _write_transaction_status(stage_root, install_dir, "swapping")
        retain_stage = True
        if before_commit is not None:
            stopped, stop_detail = before_commit()
            if not stopped:
                _write_transaction_status(stage_root, install_dir, "rolled_back")
                retain_stage = False
                return False, f"update blocked before live install swap or service start: {stop_detail}"
            runtime_stopped = True
        if records_release_assets and _read_release_asset_marker(install_dir) != marker:
            raise OSError("bundled asset baseline changed during update staging")
        if records_release_assets and _read_install_ownership_marker(install_dir)[0] != ownership_marker:
            raise OSError("install ownership marker changed during update staging")
        for name, expected in checked_replacements.items():
            path = install_dir / name
            if _has_link_component(path) or not path.is_file() or _file_digest(path) != expected:
                raise OSError(f"bundled asset changed during update staging: {name}")
        install_dir_created = not install_dir.exists()
        install_dir.mkdir(parents=True, exist_ok=True)
        if _is_link(install_dir):
            raise OSError(f"install directory became a link during update: {install_dir}")
        for source, target, is_tree in entries:
            staged, backup = payload_root / target.name, backup_root / target.name
            if _is_link(target):
                raise OSError(f"update target became a link during swap: {target}")
            if target.exists():
                moved_old.append((backup, target))
                os.replace(target, backup)
            moved_new.append((target, staged, source_digests[source], is_tree))
            os.replace(staged, target)
        for target in retired_targets:
            if _is_link(target):
                raise OSError(f"retired install target became a link during swap: {target}")
            if target.exists():
                if not stat.S_ISREG(target.lstat().st_mode):
                    raise OSError(f"retired install target became non-regular during swap: {target}")
                expected_digest = retired_file_digests.get(target.name)
                if expected_digest is not None and _file_digest(target) != expected_digest:
                    raise OSError(f"retired install target changed after migration inspection: {target}")
                backup = backup_root / target.name
                moved_old.append((backup, target))
                os.replace(target, backup)
                retired_removed.append(target.name)
        if after_swap is not None:
            activation_started = True
            accepted, detail = after_swap()
            if not accepted:
                raise RuntimeError(f"post-swap step failed: {detail}")
        _write_transaction_status(stage_root, install_dir, "committed")
        commit_complete = True
    except (Exception, KeyboardInterrupt) as exc:
        failure = "installation interrupted" if isinstance(exc, KeyboardInterrupt) else str(exc)
        if before_rollback is not None and (activation_started or (runtime_stopped and (moved_new or moved_old))):
            try:
                safe_to_restore, reason = before_rollback()
            except (Exception, KeyboardInterrupt) as guard_error:
                safe_to_restore, reason = False, str(guard_error) or type(guard_error).__name__
            if not safe_to_restore:
                retain_stage = True
                return False, f"update payload transaction failed: {failure}; rollback blocked: {reason}; recovery at {stage_root}"
        rollback_errors: list[str] = []
        for target, staged, expected_digest, is_tree in reversed(moved_new):
            try:
                if target.exists() or _is_link(target):
                    if _is_link(target):
                        raise OSError(f"replacement target became a link during rollback: {target}")
                    actual_digest = _tree_digest(target, ignored) if is_tree else _file_digest(target)
                    if actual_digest != expected_digest:
                        raise OSError(f"replacement target changed during rollback: {target}")
                    os.replace(target, staged)
            except (OSError, ValueError) as rollback_exc:
                rollback_errors.append(f"could not move replacement {target}: {rollback_exc}")
        for backup, target in reversed(moved_old):
            try:
                if _is_link(backup):
                    raise OSError(f"previous payload backup is missing or linked: {backup}")
                if not backup.exists():
                    if target.exists() and not _is_link(target):
                        continue
                    raise OSError(f"previous payload backup is missing or linked: {backup}")
                if target.exists() or _is_link(target):
                    raise OSError(f"replacement still occupies the restore target: {target}")
                os.replace(backup, target)
            except OSError as rollback_exc:
                rollback_errors.append(f"could not restore {target}: {rollback_exc}")
        recoverable = any(backup.exists() for backup, _target in moved_old)
        rollback_completion_failed = False
        if (not recoverable and not rollback_errors and after_rollback is not None
                and (runtime_stopped or moved_new or moved_old or activation_started)):
            try:
                after_rollback()
            except (Exception, KeyboardInterrupt) as callback_error:
                rollback_completion_failed = True
                rollback_errors.append(f"rollback completion failed: {str(callback_error) or type(callback_error).__name__}")
        if not recoverable and not rollback_errors:
            try:
                _write_transaction_status(stage_root, install_dir, "rolled_back")
                retain_stage = False
            except OSError as journal_error:
                rollback_errors.append(f"could not record rollback completion: {journal_error}")
        retain_stage = retain_stage or recoverable or bool(rollback_errors)
        if not recoverable:
            if install_dir_created:
                try:
                    install_dir.rmdir()
                except OSError:
                    pass
            detail = "; rollback completed" if not rollback_errors else "; " + "; ".join(rollback_errors)
        else:
            detail = f"; recoverable backups retained at {backup_root}"
            if rollback_errors:
                detail += "; " + "; ".join(rollback_errors)
        if rollback_completion_failed:
            detail += "; runtime recovery could not be confirmed; service restart not retried"
        elif runtime_stopped and (after_rollback is None or recoverable or rollback_errors):
            detail += "; runtime remains stopped after rollback; service restart skipped"
        if retain_stage and not recoverable:
            detail += f"; recovery at {stage_root}"
        return False, f"update payload transaction failed: {failure}{detail}"
    finally:
        if not commit_complete and not retain_stage and not any(backup.exists() for backup, _target in moved_old):
            shutil.rmtree(stage_root, ignore_errors=True)

    try:
        shutil.rmtree(stage_root)
    except OSError as exc:
        return True, f"update payload installed; staging and prior backups retained at {stage_root}: {exc}"
    message = "update payload installed and staged verification passed"
    if retired_removed:
        message += "; one-time dashboard cleanup removed " + ", ".join(retired_removed)
    if stop_detail and stop_detail != "no existing managed runtime":
        message += f"; {stop_detail}"
    return True, message
