"""Inspect or explicitly adopt current state and archive retained installer evidence.

Archival does not certify historical rollback. All retained files move intact.
Run with the installation's Python. Preview first, then supply the exact
observed digest and explicit current-state adoption to apply.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tomllib
import urllib.request
from urllib.parse import urlsplit

# Inspection must not populate the installed environment with bytecode.
sys.dont_write_bytecode = True

MAX_RECORD_BYTES = 64 * 1024


def _plain_path(path: Path) -> None:
    """Reject symlinks, junctions and other reparse points in existing paths."""
    for component in (path, *path.parents):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"linked path: {component}")


def _record(path: Path) -> tuple[dict, str]:
    _plain_path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_RECORD_BYTES:
        raise ValueError(f"invalid record: {path}")
    with path.open("rb") as stream:
        raw = stream.read(MAX_RECORD_BYTES + 1)
    if len(raw) > MAX_RECORD_BYTES:
        raise ValueError(f"oversized record: {path}")

    def unique(pairs: list[tuple[str, object]]) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate record field: {key}")
            result[key] = value
        return result

    value = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError(f"invalid record: {path}")
    return value, hashlib.sha256(raw).hexdigest()


def inspect(install: Path, stage: Path) -> dict:
    """Return bounded evidence and the reason this pair cannot be archived."""
    install = Path(os.path.abspath(install))
    stage = Path(os.path.abspath(stage))
    if install == install.parent or stage.parent != install.parent or not stage.name.startswith(
        f".{install.name}.update-stage-"
    ):
        raise ValueError("stage must be a named sibling of the installation")
    recovery = install.with_name(f".{install.name}.auto-update-recovery")
    _plain_path(install)
    _plain_path(stage)
    _plain_path(recovery)
    update, update_sha = _record(recovery / "update.json")
    transaction, transaction_sha = _record(stage / "transaction.json")
    if update.get("install") != str(install) or transaction.get("install") != str(install):
        raise ValueError("installation identity mismatch")
    backup = stage / "backup"
    _plain_path(backup)
    if not backup.is_dir():
        raise ValueError("missing stage backup directory")
    with os.scandir(backup) as entries:
        backup_empty = next(entries, None) is None
    return {
        "install": str(install),
        "stage": str(stage),
        "recovery": str(recovery),
        "update_status": update.get("status"),
        "update_operation": update.get("operation"),
        "update_sha256": update_sha,
        "transaction_status": transaction.get("status"),
        "transaction_sha256": transaction_sha,
        "stage_backup_empty": backup_empty,
        "archive_authorized": False,
        "reason": "No transaction-bound rollback receipt proves the stage is safe to remove from the installer guard.",
    }


def _tree(root: Path, *, content: bool) -> dict[str, str]:
    """Bound traversal, reject links, and optionally hash normalized text."""
    _plain_path(root)
    if not root.is_dir():
        raise ValueError(f"missing directory: {root}")
    result: dict[str, str] = {}
    pending = [root]
    count = 0
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                count += 1
                if count > 100_000:
                    raise ValueError("directory traversal limit exceeded")
                path = Path(entry.path)
                # Windows DirEntry.stat may omit link-count information.
                info = path.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                    raise ValueError(f"linked path: {path}")
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError(f"non-regular or hard-linked file: {path}")
                elif content:
                    if info.st_size > 8 * 1024 * 1024:
                        raise ValueError(f"oversized payload file: {path}")
                    data = path.read_bytes().replace(b"\r\n", b"\n")
                    result[path.relative_to(root).as_posix()] = hashlib.sha256(data).hexdigest()
    return result


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _git(install: Path, *args: str) -> str:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    return subprocess.run(
        ["git", "-C", str(install), *args], check=True, capture_output=True,
        text=True, timeout=15, env=env,
    ).stdout.strip()


def _toml(path: Path) -> dict:
    _plain_path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4 * 1024 * 1024:
        raise ValueError(f"invalid config: {path}")
    with path.open("rb") as stream:
        return tomllib.load(stream)


def _installed_identity(install: Path, state: Path):
    # Import only the installed package, never checkout code.
    import local_ai_hub.install_identity as identity
    if not Path(identity.__file__).absolute().is_relative_to(install / ".venv"):
        raise ValueError("run with the installed virtual environment")
    owner = identity.read_install_identity(install)
    state_owner = identity.read_state_owner_identity(state)
    if state_owner is not None and state_owner != owner:
        raise ValueError("state ownership mismatch")
    return owner, identity


def _ready(url: str) -> dict:
    parsed = urlsplit(url)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"}
            or parsed.path != "/ready" or parsed.query or parsed.fragment
            or parsed.username or parsed.password):
        raise ValueError("ready URL must be a numeric loopback /ready")

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            raise ValueError("readiness redirect refused")

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(url, timeout=3) as response:
        raw = response.read(MAX_RECORD_BYTES + 1)
    if len(raw) > MAX_RECORD_BYTES:
        raise ValueError("oversized readiness response")
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("ready") is not True:
        raise ValueError("installed Hub is not ready")
    return value


def _no_installer_process() -> None:
    """Conservatively reject live Python installer commands on Windows."""
    if os.name != "nt":
        raise ValueError("archive apply currently requires Windows process verification")
    command = (
        "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); "
        "Get-CimInstance Win32_Process -Filter \"Name = 'python.exe' OR Name = 'pythonw.exe' "
        "OR Name = 'uv.exe'\" -ErrorAction Stop | "
        "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, encoding="utf-8", timeout=10, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    records = json.loads(result.stdout) if result.stdout.strip() else []
    if isinstance(records, dict):
        records = [records]
    if not isinstance(records, list):
        raise ValueError("invalid process inventory")
    for record in records:
        line = record.get("CommandLine")
        if not isinstance(line, str) or not line:
            raise ValueError("unobservable Python or uv process")
        normalized = line.lower().replace("\\", "/")
        if any(term in normalized for term in (
            "setup.py", "update_install", "install.ps1", "pip install", "-m pip", "uv pip", "uv sync",
        )):
            raise ValueError(f"possible live installer process: {record.get('ProcessId')}")


def adoption_evidence(install: Path, stage: Path, state: Path, ready_url: str) -> dict:
    """Bind the proposed current-state adoption to independently observed inputs."""
    install = Path(os.path.abspath(install))
    stage = Path(os.path.abspath(stage))
    state = Path(os.path.abspath(state))
    summary = inspect(install, stage)
    recovery = Path(summary["recovery"])
    update, _ = _record(recovery / "update.json")
    transaction, _ = _record(stage / "transaction.json")
    if (update.get("operation") != "source_setup" or update.get("status") != "rolled_back"
            or transaction != {"install": str(install), "status": "swapping"}
            or not summary["stage_backup_empty"]):
        raise ValueError("unexpected retained transaction")
    report, report_sha = _record(install / "setup-report.json")
    migration = report.get("migration", {})
    if (report.get("status") != "requires_manual_migration" or migration.get("stage") != "apply"
            or migration.get("backups") != [] or report.get("install_dir") != str(install)
            or report.get("state_dir") != str(state)):
        raise ValueError("unexpected setup report")
    # Preserve the entire evidence trees, including the failed runtime. Reject
    # links and unknown top-level payloads before any rename.
    _tree(recovery, content=False)
    _tree(stage, content=False)
    if {p.name for p in (stage / "payload").iterdir()} != {
        "plugins", "skills", "config.toml", "config.runtime.toml"
    }:
        raise ValueError("unexpected staged payload")
    prefix = f".{install.name}.update-stage-"
    if [p for p in install.parent.iterdir() if p.name.startswith(prefix)] != [stage]:
        raise ValueError("additional update stages present")
    config = {}
    for name in ("config.toml", "config.runtime.toml"):
        current = _toml(install / name)
        staged = _toml(stage / "payload" / name)
        if current != staged:
            # The registered config migration retires models.reranker_device.
            # Accept only that exact removal; all other settings must match.
            models = current.get("models")
            migrated = dict(current)
            if name not in {"config.toml", "config.runtime.toml"} or not isinstance(models, dict) or "reranker_device" not in models:
                raise ValueError(f"configuration differs: {name}")
            migrated["models"] = {key: value for key, value in models.items() if key != "reranker_device"}
            if migrated != staged:
                raise ValueError(f"configuration differs: {name}")
        config[name] = {"current": _digest(current), "staged": _digest(staged)}
    configured_state = _toml(install / "config.toml").get("server", {}).get("state_dir")
    if not configured_state or Path(configured_state) != state:
        raise ValueError("configured state directory mismatch")
    payload = {}
    for name in ("plugins", "skills"):
        current = _tree(install / name, content=True)
        staged = _tree(stage / "payload" / name, content=True)
        differences = {key for key in current.keys() | staged.keys() if current.get(key) != staged.get(key)}
        allowed = {"ollama-quality-routing/SKILL.md"} if name == "skills" else set()
        if differences - allowed:
            raise ValueError(f"unexpected {name} differences: {sorted(differences - allowed)[:5]}")
        payload[name] = {"current": _digest(current), "staged": _digest(staged)}
    if _git(install, "status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("source checkout is not clean")
    revision = _git(install, "rev-parse", "HEAD")
    owner, identity = _installed_identity(install, state)
    ready = _ready(ready_url)
    fingerprint = ready.get("runtime_source_sha256")
    if (ready.get("install_id") != owner.install_id or not isinstance(fingerprint, str)
            or len(fingerprint) != 64 or any(c not in "0123456789abcdef" for c in fingerprint)
            or ready.get("version") != importlib.metadata.version("local-ai-hub")):
        raise ValueError("runtime identity or version mismatch")
    evidence = {
        "records": [summary["update_sha256"], summary["transaction_sha256"], report_sha],
        "install": str(install), "stage": str(stage), "state": str(state),
        "install_id": owner.install_id, "revision": revision,
        "runtime_source_sha256": fingerprint, "version": ready["version"],
        "config": config, "payload": payload, "ready_url": ready_url,
    }
    return {"evidence": evidence, "digest": _digest(evidence),
            "meaning": "Explicit adoption of current state; historical rollback remains unproven."}


def archive(install: Path, stage: Path, state: Path, ready_url: str, expected: str) -> dict:
    """Move intact evidence under the install mutex after explicit adoption."""
    install = Path(os.path.abspath(install))
    stage = Path(os.path.abspath(stage))
    state = Path(os.path.abspath(state))
    _, identity = _installed_identity(install, state)
    from local_ai_hub.file_locks import exclusive_file_update
    import local_ai_hub.file_locks as locks
    if not Path(locks.__file__).absolute().is_relative_to(install / ".venv"):
        raise ValueError("installation lock implementation is not installed")
    lock = install.with_name(f".{install.name}.hub-install")
    _plain_path(lock)
    with exclusive_file_update(lock, timeout=0.2):
        _no_installer_process()
        evidence = adoption_evidence(install, stage, state, ready_url)
        if not expected or evidence["digest"] != expected:
            raise ValueError("evidence changed or expected digest missing")
        recovery = Path(evidence["evidence"]["install"]).with_name(f".{install.name}.auto-update-recovery")
        destination = install.with_name(f".{install.name}.retained-evidence-{expected[:16]}")
        _plain_path(destination)
        destination.mkdir(exist_ok=False)
        moved = False
        try:
            os.rename(recovery, destination / recovery.name)
            moved = True
            os.rename(stage, destination / stage.name)
        except OSError as exc:
            if moved:
                try:
                    os.rename(destination / recovery.name, recovery)
                except OSError as rollback_error:
                    raise RuntimeError(f"archive outcome requires inspection at {destination}: {rollback_error}") from exc
            raise RuntimeError(f"archive failed; inspect evidence directory {destination}: {exc}") from exc
    return {"archived": str(destination), "digest": expected,
            "meaning": "Current state adopted; original records preserved without modification."}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", type=Path, required=True)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--state", type=Path)
    parser.add_argument("--ready-url")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--adopt-current", action="store_true",
                        help="Explicitly adopt the verified current state without asserting historical rollback")
    parser.add_argument("--expected-digest")
    args = parser.parse_args(argv)
    try:
        if args.apply:
            if not (args.adopt_current and args.expected_digest and args.state and args.ready_url):
                raise ValueError("apply requires --adopt-current, --expected-digest, --state and --ready-url")
            result = archive(args.install, args.stage, args.state, args.ready_url, args.expected_digest)
        elif args.state and args.ready_url:
            result = adoption_evidence(args.install, args.stage, args.state, args.ready_url)
        else:
            result = inspect(args.install, args.stage)
    except (OSError, ValueError, UnicodeError, RuntimeError, ImportError, subprocess.SubprocessError) as exc:
        print(json.dumps({"archive_authorized": False, "reason": str(exc)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
