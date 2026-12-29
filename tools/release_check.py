from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import struct
import tempfile
import time
import tomllib
import wave
import zlib
from pathlib import Path, PurePosixPath
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]


def _constraint_pin_errors(path: Path) -> list[str]:
    """Validate the exact, unconditional pins used by release and CI."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError) as exc:
        return [f"{path.name}: cannot read constraints: {exc}"]
    errors: list[str] = []
    seen: set[str] = set()
    for number, line in enumerate(lines, 1):
        line = re.split(r"\s+#", line.strip(), maxsplit=1)[0].strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(
            r"([A-Za-z0-9][A-Za-z0-9._-]*)=="
            r"((?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*(?:(?:a|b|rc)[0-9]+)?"
            r"(?:\.post[0-9]+)?(?:\.dev[0-9]+)?(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?)",
            line, flags=re.IGNORECASE,
        )
        if match is None:
            errors.append(f"{path.name}:{number}: expected an exact package==version pin")
            continue
        name = re.sub(r"[-_.]+", "-", match.group(1)).lower()
        if name in seen:
            errors.append(f"{path.name}:{number}: duplicate constraint for {name}")
        seen.add(name)
    if not seen and not errors:
        errors.append(f"{path.name}: no package constraints")
    return errors


def normalize_scope_paths(paths: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Accept distinct exact Git-relative file names only."""
    if not isinstance(paths, (list, tuple)) or not 1 <= len(paths) <= 512:
        raise ValueError("Select between 1 and 512 exact scope paths")
    if any(type(path) is not str or not path or "\\" in path or ":" in path or "\x00" in path
           or any(part in {"", ".", ".."} for part in path.split("/")) for path in paths):
        raise ValueError("Scope paths must be exact Git-relative file names")
    if len(set(paths)) != len(paths):
        raise ValueError("Duplicate scope path")
    return tuple(sorted(paths))


def candidate_identity(
    root: Path, *, include_file_fingerprints: bool = False, include_content_hashes: bool = False,
    scope_paths: tuple[str, ...] | None = None,
) -> dict[str, object]:
    """Fingerprint the index and physical Git-visible files without publishing contents."""
    root = root.resolve()

    def git(*args: str) -> bytes:
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env["GIT_OPTIONAL_LOCKS"] = "0"
        return subprocess.run(
            ["git", "-c", "core.quotepath=false", *args], cwd=root,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=60, env=env,
        ).stdout

    if Path(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve() != root:
        raise ValueError("candidate root must be the Git checkout root")
    head = git("rev-parse", "HEAD").decode("ascii").strip()
    scope = normalize_scope_paths(scope_paths) if scope_paths is not None else None
    pathspec = tuple(f":(literal){path}" for path in scope) if scope else ()

    def index_inventory() -> list[bytes]:
        return list(filter(None, git("ls-files", "--stage", "-z", *(("--", *pathspec) if scope else ())).split(b"\0")))

    def untracked_inventory() -> list[bytes]:
        return git("ls-files", "--others", "--exclude-standard", "-z",
                   *(("--", *pathspec) if scope else ())).split(b"\0")

    index_entries = index_inventory()
    tracked = []
    for entry in index_entries:
        metadata, name = entry.split(b"\t", 1)
        mode, _oid, stage = metadata.split()
        if mode == b"160000" or stage != b"0":
            raise ValueError("candidate binding does not support submodules or unmerged paths")
        tracked.append(name)
    digest = hashlib.sha256()
    file_fingerprints: dict[str, str] | None = {} if include_file_fingerprints else None
    content_hashes: dict[str, str] | None = {} if include_content_hashes else None

    def add(data: bytes) -> None:
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)

    add(head.encode("ascii"))
    if scope:
        add(b"local-ai-hub-scoped-candidate/1")
        for path in scope:
            add(os.fsencode(path))
    for entry in index_entries:
        add(entry)

    def fingerprint_file(name: bytes, *, allow_missing: bool) -> None:
        file_digest = hashlib.sha256()

        def add_file(data: bytes) -> None:
            add(data)
            file_digest.update(len(data).to_bytes(8, "big"))
            file_digest.update(data)

        path = root / os.fsdecode(name)
        if not path.is_relative_to(root) or any(part == ".." for part in Path(os.fsdecode(name)).parts):
            raise ValueError("candidate path escapes checkout")
        def linked_parents() -> list[tuple[str, str]]:
            links = []
            for parent in path.parents:
                if parent == root:
                    break
                if parent.is_symlink() or getattr(parent, "is_junction", lambda: False)():
                    target = parent.resolve(strict=True)
                    if not target.is_relative_to(root):
                        raise ValueError(f"candidate link escapes checkout: {os.fsdecode(name)}")
                    links.append((parent.relative_to(root).as_posix(), target.relative_to(root).as_posix()))
            return links

        links = linked_parents()
        add_file(name)
        for link, target in links:
            add_file(os.fsencode(link))
            add_file(os.fsencode(target))
        try:
            info = path.lstat()
        except FileNotFoundError:
            if not allow_missing:
                raise
            add_file(b"missing")
            if file_fingerprints is not None:
                file_fingerprints[os.fsdecode(name)] = file_digest.hexdigest()
            return
        add_file(str(stat.S_IMODE(info.st_mode)).encode("ascii"))
        if stat.S_ISLNK(info.st_mode):
            # Checks can follow a file link to content outside the Git-visible
            # inventory. Binding only the link text would miss target changes.
            raise ValueError(f"candidate file link is unsupported: {os.fsdecode(name)}")
        elif stat.S_ISREG(info.st_mode):
            content = hashlib.sha256()
            with path.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                if not os.path.samestat(info, opened):
                    raise ValueError("candidate file changed before hashing")
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    content.update(chunk)
                after = os.fstat(stream.fileno())
            current = path.lstat()
            # Windows can report creation time for lstat's ctime and modification
            # time for fstat's ctime. Compare ctime within each stat interface.
            identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
            if (identity(info) != identity(opened) or identity(opened) != identity(after)
                    or identity(after) != identity(current) or info.st_ctime_ns != current.st_ctime_ns
                    or opened.st_ctime_ns != after.st_ctime_ns):
                raise ValueError("candidate file changed during hashing")
            if content_hashes is not None:
                content_hashes[os.fsdecode(name)] = content.hexdigest()
            add_file(b"file")
            add_file(content.digest())
        else:
            raise ValueError("candidate contains an unsupported file type")
        if linked_parents() != links:
            raise ValueError("candidate directory link changed during hashing")
        if file_fingerprints is not None:
            file_fingerprints[os.fsdecode(name)] = file_digest.hexdigest()

    untracked = untracked_inventory()
    if scope:
        visible = {os.fsdecode(name) for name in (*tracked, *filter(None, untracked))}
        if visible != set(scope):
            raise ValueError("Scope must name exact Git-visible files")
    for name in sorted(tracked):
        fingerprint_file(name, allow_missing=True)
    for name in sorted(filter(None, untracked)):
        fingerprint_file(name, allow_missing=False)
    if (git("rev-parse", "HEAD").decode("ascii").strip() != head
            or index_inventory() != index_entries
            or untracked_inventory() != untracked):
        raise ValueError("candidate Git state changed during fingerprinting")
    identity: dict[str, object] = {"head": head, "sha256": digest.hexdigest()}
    if file_fingerprints is not None:
        identity["file_fingerprints"] = file_fingerprints
        identity["index_entries"] = {
            os.fsdecode(entry.split(b"\t", 1)[1]): entry.split(b"\t", 1)[0].decode("ascii")
            for entry in index_entries
        }
    if content_hashes is not None:
        identity["file_content_sha256"] = content_hashes
    return identity

_TOP_LEVEL_FORBIDDEN_DIRS = {
    ".agents",
    ".merge-checks",
    "_local_ai_hub_patch",
    ".pytest_cache",
    ".serena",
    ".superpowers",
    ".venv",
    "build",
    "dist",
    "state",
    "tool-envs",
    "wheel-smoke",
    ".worktrees",
}
_FORBIDDEN_DIR_NAMES = {"__pycache__"}
_FORBIDDEN_FILE_NAMES = {
    "config.toml",
    ".local-ai-hub.zip",
    "ORIGINAL_REQUEST.md",
    "setup-report.json",
    ".local-ai-hub-install-ownership.json",
}
_FORBIDDEN_SUFFIXES = {".pyc", ".pyo", ".sqlite3", ".whl"}
_ALLOWED_RUNTIME_PLACEHOLDERS = {"data/.gitkeep", "generated/.gitkeep"}
# Canonical source files that are intentionally tracked inside otherwise-forbidden directories.
# These exact relative paths are always permitted even in strict-tree mode.
_CANONICAL_TRACKED_IN_FORBIDDEN = frozenset({
    ".agents/plugins/marketplace.json",  # Codex local marketplace — canonical source, not runtime data
})


def _live_smoke_png() -> bytes:
    """Build a valid tiny RGB PNG without depending on Pillow."""
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    pixels = b"".join(b"\x00" + (b"\xff\x00\x00" * 64) for _ in range(64))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


_PREPROCESSING_ONLY_MODELS = {"qwen2.5-coder:0.5b", "qwen2.5-coder:1.5b"}


def _installed_model_names(payload: dict[str, object]) -> set[str] | None:
    inventory = payload.get("data")
    if payload.get("object") != "list" or not isinstance(inventory, list):
        return None
    names: set[str] = set()
    for item in inventory:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
            return None
        names.add(item["id"].strip().casefold())
    return names


def _configured_foreground_model(
    status: dict[str, object], inventory: set[str] | None, roles: tuple[str, ...],
) -> tuple[str | None, str]:
    if inventory is None:
        return None, "model_inventory_unavailable"
    models = status.get("models") if isinstance(status.get("models"), dict) else {}
    configured = {
        str(models.get(role) or "").strip()
        for role in roles
        if str(models.get(role) or "").strip()
    }
    configured = {
        model for model in configured
        if model.casefold() not in _PREPROCESSING_ONLY_MODELS
    }
    if not configured:
        return None, "foreground_model_not_configured"
    candidates = [
        str(models[role]).strip() for role in roles
        if str(models.get(role) or "").strip() in configured
    ]
    for model in dict.fromkeys(candidates):
        if model.casefold() in inventory:
            return model, "available"
    return None, "configured_model_unavailable"


def _reported_route_state(payload: dict[str, object], expected: str) -> str:
    route = payload.get("route") if isinstance(payload.get("route"), dict) else {}
    actual = str(route.get("model") or "").strip()
    if not actual:
        return "model_route_unreported"
    if actual.casefold() in _PREPROCESSING_ONLY_MODELS:
        return "preprocessing_model_routed"
    if actual.casefold() != expected.casefold():
        return "model_route_mismatch"
    return "available"


def _response_text(payload: dict[str, object]) -> str | None:
    value = payload.get("text") or payload.get("summary") or payload.get("response") or payload.get("result")
    if isinstance(value, dict):
        value = value.get("text") or value.get("summary") or value.get("response")
    return value.strip() if isinstance(value, str) else None


def _version_from_init(root: Path) -> str:
    text = (root / "src" / "local_ai_hub" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
    if not match:
        raise ValueError("src/local_ai_hub/__init__.py does not define __version__")
    return match.group(1)


def _python_toolchain_errors(pyproject: dict[str, object]) -> list[str]:
    """Keep compatibility checks on the oldest supported Python interpreter."""
    project = pyproject.get("project", {})
    tools = pyproject.get("tool", {})
    if not isinstance(project, dict) or not isinstance(tools, dict):
        return ["project and tool metadata must be tables"]
    requirement = project.get("requires-python", "")
    minimum = re.search(r"(?:^|,)\s*>=\s*(3)\.(\d+)(?:\.\d+)?\s*(?:$|,)", str(requirement))
    if minimum is None:
        return ["requires-python must declare the minimum supported Python interpreter"]
    major, minor = minimum.groups()
    expected = {"mypy": ("python_version", f"{major}.{minor}"), "ruff": ("target-version", f"py{major}{minor}")}
    errors = []
    for name, (key, value) in expected.items():
        config = tools.get(name, {})
        actual = config.get(key) if isinstance(config, dict) else None
        if actual != value:
            errors.append(f"tool.{name}.{key} must target supported Python {major}.{minor}: expected {value!r}, found {actual!r}")
    return errors


def _release_status_error(status: object, *, strict_tree: bool) -> str | None:
    if status == "production-ready":
        return None
    if not strict_tree and status == "release-candidate":
        return None
    return "RELEASE.json status must be production-ready"


_INSTALLED_ENV_DIRS = {".venv", "tool-envs", "state", ".serena", ".agents", ".superpowers", ".worktrees", ".merge-checks"}


def _iter_release_hygiene_violations(
    root: Path, *, post_test: bool = False, allow_installed: bool = False,
    strict_tree: bool = False,
) -> Iterable[str]:
    """Yield working-tree or strict release-tree violations.

    Working-tree and strict-tree checks ignore disposable Python and pytest
    caches; package contents are validated separately during release checks.

    ``post_test`` tolerates only known test/install caches that are expected to be
    cleaned before packaging. Runtime databases, local configuration, generated
    payloads and internal workspace files remain fatal so cleanup cannot mask them.

    ``allow_installed`` additionally allows managed runtime/tool environments
    (``.venv``, ``tool-envs``, and ``state``) present in active developer checkouts.
    """
    if strict_tree and (post_test or allow_installed):
        raise ValueError("strict_tree cannot allow test or installed payloads")
    if allow_installed:
        post_test = True

    verified_reset_backups: set[str] = set()
    if allow_installed:
        for candidate in root.iterdir():
            if candidate.name.startswith("state.embedding-reset-v8.0-") and _is_verified_embedding_reset_backup(candidate):
                verified_reset_backups.add(candidate.name)

    def _is_canonical_agents_tree(agents_dir: Path) -> bool:
        if agents_dir.is_symlink() or not agents_dir.is_dir():
            return False
        allowed_dirs = {".agents", ".agents/plugins"}
        found_files: set[str] = set()
        for dp, dns, fns in os.walk(agents_dir, topdown=True, followlinks=False):
            dp_path = Path(dp)
            dns[:] = sorted(dns)
            for d in dns:
                sub = dp_path / d
                rel_d = sub.relative_to(root).as_posix()
                if sub.is_symlink() or rel_d not in allowed_dirs:
                    return False
            for f in fns:
                fp = dp_path / f
                if fp.is_symlink():
                    return False
                found_files.add(fp.relative_to(root).as_posix())
        return bool(found_files) and found_files <= _CANONICAL_TRACKED_IN_FORBIDDEN

    def _ignored_untracked_desktop_build() -> bool:
        # Cargo's local target may contain active builds and temporary fixtures.
        # Never exempt tracked files or a directory without an ignore rule.
        if not (root / ".git").exists():
            return False
        try:
            ignored = subprocess.run(
                ["git", "check-ignore", "-q", "--no-index", "--", "desktop/target/"],
                cwd=root, capture_output=True, timeout=5,
            )
            tracked = subprocess.run(
                ["git", "ls-files", "-z", "--", "desktop/target"],
                cwd=root, capture_output=True, timeout=5,
            )
            return ignored.returncode == 0 and tracked.returncode == 0 and not tracked.stdout
        except (OSError, subprocess.TimeoutExpired):
            return False

    violations: list[str] = []
    skipped_dirnames = {".git", "__pycache__", ".pytest_cache"}
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        dir_p = Path(dirpath)
        rel_dir = dir_p.relative_to(root)
        dir_parts = () if rel_dir == Path(".") else rel_dir.parts

        pruned_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in skipped_dirnames:
                continue
            if (allow_installed and rel_dir == Path("desktop") and d == "target"
                    and _ignored_untracked_desktop_build()):
                continue
            if not dir_parts:
                if d in verified_reset_backups:
                    continue
                if allow_installed and (d in _INSTALLED_ENV_DIRS or d in {"build", "generated", "data"}):
                    continue
                if post_test and d.endswith(".egg-info"):
                    continue
                if d in _TOP_LEVEL_FORBIDDEN_DIRS:
                    if d == ".agents" and _is_canonical_agents_tree(dir_p / d):
                        continue
                    violations.append(f"forbidden directory: {d}/")
                    continue
            else:
                if post_test and d.endswith(".egg-info"):
                    continue
                if d in _FORBIDDEN_DIR_NAMES or d.endswith(".egg-info"):
                    rel_d = (rel_dir / d).as_posix()
                    violations.append(f"forbidden directory: {rel_d}/")
            pruned_dirs.append(d)
        dirnames[:] = pruned_dirs

        for fn in sorted(filenames):
            path = dir_p / fn
            rel = (Path(fn) if not dir_parts else (rel_dir / fn)).as_posix()
            parts = (*dir_parts, fn)
            if path.suffix in {".pyc", ".pyo"}:
                continue
            if allow_installed:
                if parts[0] in _INSTALLED_ENV_DIRS or parts[0] == "build" or parts[0] in {"generated", "data"}:
                    continue
                if fn in {"config.toml", ".local-ai-hub.zip", "setup-report.json", ".local-ai-hub-install-ownership.json"}:
                    continue
                if fn.startswith("setup-report") and fn.endswith(".json"):
                    continue
                if fn.endswith("-ownership.json"):
                    continue
                if ".local-ai-hub-backup-" in fn or fn.startswith("config.toml.bak"):
                    continue
                if parts[0] == ".local-ai-hub" and len(parts) > 1 and parts[1] == "telemetry":
                    continue
            if post_test and fn.startswith(".coverage"):
                continue
            if not dir_parts and fn in _TOP_LEVEL_FORBIDDEN_DIRS:
                # Top-level regular file sharing a forbidden directory name.
                violations.append(f"forbidden directory: {rel}/")
                continue
            if any(part in _FORBIDDEN_DIR_NAMES for part in parts):
                violations.append(f"compiled cache payload: {rel}")
                continue
            if any(part == "telemetry" for part in parts) or fn == "agents.jsonl":
                violations.append(f"telemetry payload: {rel}")
                continue
            if rel in _ALLOWED_RUNTIME_PLACEHOLDERS:
                continue
            if parts[0] in {"data", "generated"}:
                violations.append(f"generated/runtime payload: {rel}")
                continue
            if fn in _FORBIDDEN_FILE_NAMES or fn.startswith("config.toml.bak"):
                violations.append(f"local-only file: {rel}")
                continue
            if fn.startswith("setup-report") and fn.endswith(".json"):
                violations.append(f"local install report: {rel}")
                continue
            if fn.endswith("-ownership.json") and not fn.startswith("test_"):
                violations.append(f"local ownership state: {rel}")
                continue
            if fn.startswith(".coverage"):
                violations.append(f"coverage payload: {rel}")
                continue
            if ".local-ai-hub-backup-" in fn:
                violations.append(f"backup payload: {rel}")
                continue
            if path.suffix in _FORBIDDEN_SUFFIXES or ".sqlite3-" in fn:
                violations.append(f"runtime/build payload: {rel}")

    yield from sorted(violations)


def _hygiene_git_visibility(root: Path, violations: list[str]) -> dict[str, object]:
    """Classify ignored paths for remediation without changing the release gate."""
    paths = []
    for violation in violations:
        _, separator, rel = violation.partition(": ")
        candidate = PurePosixPath(rel)
        if (separator and rel and "\\" not in rel and not candidate.is_absolute()
                and ".." not in candidate.parts and ":" not in rel):
            paths.append(rel)
    if not violations:
        return {"status": "complete", "ignored_count": 0, "other_count": 0}
    if not (root / ".git").exists() or len(paths) > 4096:
        return {"status": "unavailable", "ignored_count": None, "other_count": None}
    try:
        result = subprocess.run(
            ["git", "check-ignore", "-z", "--stdin"], cwd=root,
            input=b"".join(os.fsencode(path) + b"\0" for path in paths),
            capture_output=True, timeout=30, check=False,
        )
        if result.returncode not in (0, 1):
            raise OSError("git check-ignore failed")
        ignored = {os.fsdecode(path) for path in result.stdout.split(b"\0") if path}
    except (OSError, subprocess.SubprocessError):
        return {"status": "unavailable", "ignored_count": None, "other_count": None}
    count = sum(path in ignored for path in paths)
    return {"status": "complete", "ignored_count": count, "other_count": len(violations) - count}


def _is_verified_embedding_reset_backup(path: Path) -> bool:
    """Allow only complete, manifest-bound v8 migration backups in live checkouts."""
    if path.is_symlink() or not path.is_dir():
        return False
    manifest_path = path / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(manifest, dict) or manifest.get("format") != 1 or manifest.get("migration") != "8.0":
        return False
    entries = manifest.get("databases")
    if not isinstance(entries, list) or not entries:
        return False
    expected: set[str] = set()
    allowed_names = {"rag.sqlite3", "cache.sqlite", "cache.sqlite3", "semantic-cache.sqlite3", "agent_state.sqlite", "agent_state.sqlite3"}
    for entry in entries:
        if not isinstance(entry, str) or "\\" in entry:
            return False
        relative = PurePosixPath(entry)
        if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts) or relative.name not in allowed_names:
            return False
        normalized = relative.as_posix()
        if normalized in expected:
            return False
        expected.add(normalized)
    actual: set[str] = set()
    try:
        for item in path.rglob("*"):
            if item.is_symlink():
                return False
            if item.is_file():
                actual.add(item.relative_to(path).as_posix())
    except OSError:
        return False
    return actual == expected | {"manifest.json"}


def run_checks(root: Path, *, expected_version: str | None = None, post_test: bool = False, allow_installed: bool = False, strict_tree: bool = False) -> dict[str, object]:
    errors: list[str] = []
    checks: list[dict[str, object]] = []

    try:
        pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        package_version = str(pyproject["project"]["version"])
        init_version = _version_from_init(root)
        release = json.loads((root / "RELEASE.json").read_text(encoding="utf-8"))
        release_version = str(release.get("version", ""))
        toolchain_errors = _python_toolchain_errors(pyproject)
        checks.append({"name": "python-toolchain", "ok": not toolchain_errors, "errors": toolchain_errors})
        errors.extend(toolchain_errors)
        version_ok = len({package_version, init_version, release_version}) == 1
        checks.append({
            "name": "version-consistency",
            "ok": version_ok,
            "versions": {"pyproject": package_version, "package": init_version, "release": release_version},
        })
        if not version_ok:
            errors.append("version metadata is inconsistent")
        status_error = _release_status_error(release.get("status"), strict_tree=strict_tree)
        checks.append({
            "name": "release-status", "ok": status_error is None,
            "status": release.get("status"), "strict": strict_tree,
        })
        if status_error:
            errors.append(status_error)
        if expected_version:
            normalized_expected = str(expected_version).strip()
            if normalized_expected.startswith("v"):
                normalized_expected = normalized_expected[1:]
            expected_ok = normalized_expected == package_version
            checks.append({"name": "expected-version", "ok": expected_ok, "expected": normalized_expected, "actual": package_version})
            if not expected_ok:
                errors.append(f"expected release version {normalized_expected!r}, found {package_version!r}")
    except Exception as exc:
        checks.append({"name": "version-consistency", "ok": False, "error": str(exc)})
        errors.append(f"version metadata check failed: {exc}")
        package_version = ""

    source_defaults = root / "src" / "local_ai_hub" / "defaults.toml"
    root_defaults = root / "defaults.toml"
    defaults_ok = False
    if source_defaults.is_file() and root_defaults.is_file():
        try:
            source_values = tomllib.loads(source_defaults.read_text(encoding="utf-8"))
            packaged_values = tomllib.loads(root_defaults.read_text(encoding="utf-8"))
            defaults_ok = source_values == packaged_values
        except (OSError, UnicodeError, tomllib.TOMLDecodeError):
            defaults_ok = False
    checks.append({"name": "defaults-consistency", "ok": defaults_ok})
    if not defaults_ok:
        errors.append("root defaults.toml and packaged defaults.toml differ")

    manifest = (root / "MANIFEST.in").read_text(encoding="utf-8")
    manifest_ok = (
        "include config.toml\n" not in manifest
        and "include config.toml.example" in manifest
        and "include requirements-openvino.txt" in manifest
    )
    checks.append({"name": "manifest-hygiene", "ok": manifest_ok})
    if not manifest_ok:
        errors.append("MANIFEST.in must ship config.toml.example and requirements-openvino.txt, never local config.toml")

    constraints_files = [
        root / "tools" / "release-runtime-constraints.txt",
        root / "tools" / "ci-constraints-py3.13.txt",
        root / "tools" / "ci-constraints-py3.11.txt",
    ]
    constraint_errors = [error for path in constraints_files for error in _constraint_pin_errors(path)]
    constraints_ok = not constraint_errors
    checks.append({"name": "constraints-consistency", "ok": constraints_ok, "errors": constraint_errors})
    errors.extend(constraint_errors)

    required_docs = {
        "README.md",
        "LICENSE",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "docs/INSTALLATION.md",
        "docs/CONFIGURATION.md",
        "docs/MCP_AND_AGENTS.md",
        "docs/OPERATIONS.md",
    }
    missing_docs = sorted(item for item in required_docs if not (root / item).is_file())
    checks.append({"name": "public-docs", "ok": not missing_docs, "missing": missing_docs})
    errors.extend(f"missing public release file: {item}" for item in missing_docs)

    hygiene = list(_iter_release_hygiene_violations(
        root, post_test=post_test, allow_installed=allow_installed, strict_tree=strict_tree,
    ))
    checks.append({"name": "workspace-hygiene", "ok": not hygiene, "violations": hygiene,
                   "git_visibility": _hygiene_git_visibility(root, hygiene)})
    errors.extend(hygiene)

    if (root / ".git").exists():
        import subprocess
        try:
            git_proc = subprocess.run(
                ["git", "ls-files", "-z"],
                cwd=str(root),
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            if git_proc.returncode == 0:
                tracked_violations = []
                for line in filter(None, git_proc.stdout.split("\0")):
                    fn = Path(line).name
                    if fn.startswith("setup-report") and fn.endswith(".json"):
                        tracked_violations.append(f"tracked install report: {line}")
                    elif fn.endswith("-ownership.json") and not fn.startswith("test_"):
                        tracked_violations.append(f"tracked ownership state: {line}")
                    elif line in {"config.toml", ".local-ai-hub.zip", "ORIGINAL_REQUEST.md"}:
                        tracked_violations.append(f"tracked local payload: {line}")
                    elif fn == "agents.jsonl" or "telemetry/" in line.replace("\\", "/") or line.replace("\\", "/").startswith(".local-ai-hub/telemetry"):
                        tracked_violations.append(f"tracked telemetry payload: {line}")
                checks.append({"name": "tracked-file-hygiene", "ok": not tracked_violations, "violations": tracked_violations})
                errors.extend(tracked_violations)
            else:
                error = f"tracked-file hygiene could not be verified: git ls-files exited {git_proc.returncode}"
                checks.append({"name": "tracked-file-hygiene", "ok": False, "error": error})
                errors.append(error)
        except Exception as exc:
            checks.append({"name": "tracked-file-hygiene", "ok": False, "error": str(exc)})
            errors.append(f"tracked-file hygiene could not be verified: {exc}")

    if package_version:
        readme = (root / "README.md").read_text(encoding="utf-8")
        changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        security = (root / "SECURITY.md").read_text(encoding="utf-8") if (root / "SECURITY.md").is_file() else ""
        major_series = f"{package_version.split('.')[0]}.x"
        security_ok = major_series in security
        docs_version_ok = package_version in readme and re.search(rf"^##\s+{re.escape(package_version)}\b", changelog, re.MULTILINE) is not None and security_ok
        checks.append({"name": "release-doc-version", "ok": docs_version_ok})
        if not docs_version_ok:
            if not security_ok:
                errors.append(f"SECURITY.md does not reference the current major series {major_series}")
            else:
                errors.append(f"README.md/CHANGELOG.md are not aligned to {package_version}")

    return {"success": not errors, "root": str(root), "errors": errors, "checks": checks}


def run_live_smoke(root: Path) -> dict[str, object]:
    """Run bounded production-path checks against the configured live Hub.

    Kept opt-in: packaging checks must remain usable without a running Ollama
    instance, while the release operator can explicitly require live evidence.
    """
    sys.path.insert(0, str(root / "src"))
    from local_ai_hub.client import HubClient

    config = root / "config.toml"
    client = HubClient(config_path=str(config) if config.is_file() else None)
    checks: list[dict[str, object]] = []
    errors: list[str] = []

    try:
        try:
            model_inventory_payload = client.get("/api/models", timeout=10)
        except Exception:
            model_inventory_payload = {}
        installed_models = _installed_model_names(model_inventory_payload)
        checks.append({
            "name": "live-model-inventory", "ok": installed_models is not None,
            "status": "available" if installed_models is not None else "not_verified",
            "model_count": len(installed_models) if installed_models is not None else None,
        })
        if installed_models is None:
            errors.append("live model inventory was not verified")

        health = client.get("/health")
        health_ok = health.get("success") is True and bool(health.get("hub_online"))
        checks.append({"name": "live-health", "ok": health_ok, "version": health.get("version")})
        if not health_ok:
            errors.append("live health check failed")

        status = client.status(detail="brief")
        benchmark_model, benchmark_model_state = _configured_foreground_model(
            status, installed_models, ("opencode", "fast_code", "general", "heavy_code", "reasoning"),
        )
        reasoning_model, reasoning_model_state = _configured_foreground_model(status, installed_models, ("heavy_code", "reasoning"))
        dependency_status = status.get("dependency_status") if isinstance(status.get("dependency_status"), dict) else {}
        degraded_dependencies = [
            {
                "service": name,
                "classification": "probe_timeout" if detail.get("reason") == "probe_timeout" else "degraded",
            }
            for name, detail in dependency_status.items()
            if isinstance(detail, dict) and detail.get("degraded") is True
        ]
        status_ok = (
            status.get("success") is True
            and status.get("hub_online") is True
            and status.get("degraded") is not True
        )
        checks.append({
            "name": "live-status", "ok": status_ok, "hub_online": status.get("hub_online"),
            "degraded": bool(status.get("degraded", False)),
            "degraded_dependencies": degraded_dependencies,
        })
        if not status_ok:
            errors.append("live status check failed")

        ollama_ready = status.get("ollama_online") is True
        reason_available = ollama_ready and reasoning_model is not None
        reason = client.post("/api/reason", {
            "problem": "Answer with exactly the word READY.",
            "context": "Release smoke test. No repository changes.",
            "max_tokens": 160,
            "delivery": "sync",
            "response_profile": "compact",
        }, timeout=45) if reason_available else {}
        reason_route_state = _reported_route_state(reason, reasoning_model) if reason_available else reasoning_model_state
        reason_text = _response_text(reason)
        model_ok = (
            reason_available and reason.get("success") is True
            and reason_route_state == "available" and reason_text == "READY"
        )
        model_state = (
            "verified" if model_ok
            else "not_verified" if not reason_available or (
                reason.get("success") is True
                and (reason_route_state == "model_route_unreported" or reason_text is None)
            )
            else "failed"
        )
        if model_ok:
            model_classification = "success"
        elif not reason_available:
            model_classification = "ollama_offline" if not ollama_ready else reasoning_model_state
        elif reason.get("success") is not True:
            model_classification = "request_failed"
        elif reason_route_state != "available":
            model_classification = reason_route_state
        elif reason_text is None:
            model_classification = "response_not_available"
        else:
            model_classification = "response_mismatch"
        checks.append({
            "name": "live-model", "ok": model_ok,
            "status": model_state,
            "model": reason.get("model") or reasoning_model,
            "expected_response": "READY",
            "classification": model_classification,
        })
        if not model_ok:
            errors.append("live model smoke failed or was not verified")

        async_job = {}
        if reason_available:
            for _ in range(3):
                async_job = client.post("/api/async-jobs", {
                    "action": "submit", "job_action": "reason",
                    "task": "Answer with exactly the word ASYNC_READY.",
                    "context": "Release async smoke test.", "max_tokens": 160,
                }, timeout=15)
                admission = async_job.get("admission") if isinstance(async_job.get("admission"), dict) else {}
                admission_rejected = async_job.get("state") == "rejected"
                pressure_rejection = admission_rejected and admission.get("reason") in {
                    "resource_pressure",
                    "queue_limit",
                }
                if async_job.get("retryable") is True and not async_job.get("job_id") and not pressure_rejection:
                    time.sleep(2.0)
                    continue
                break
        job_id = str(async_job.get("job_id") or "")
        async_result: dict[str, object] = async_job
        async_wait: dict[str, object] = {}
        if job_id:
            async_wait = client.post("/api/async-jobs", {"action": "wait", "job_id": job_id, "timeout_seconds": 45}, timeout=50)
            async_result = async_wait
            if async_wait.get("terminal") is True and async_wait.get("state") == "done":
                async_result = client.post("/api/async-jobs", {"action": "result", "job_id": job_id}, timeout=15)
        async_payload = async_result.get("result") if isinstance(async_result.get("result"), dict) else async_result
        async_result_verified = (
            async_wait.get("terminal") is True and async_wait.get("state") == "done"
            and async_result.get("terminal") is True and async_result.get("state") == "done"
            and async_result.get("success") is True
        )
        async_route_state = _reported_route_state(async_payload, reasoning_model) if async_result_verified else ""
        async_text = _response_text(async_payload)
        async_ok = (
            reason_available and bool(job_id)
            and async_result_verified
            and async_route_state == "available"
            and async_text is not None and bool(async_text.strip())
        )
        async_terminal_failure = async_wait.get("terminal") is True and async_wait.get("state") != "done"
        async_not_verified = (
            not reason_available
            or bool(job_id) and async_wait.get("terminal") is not True
            or async_wait.get("state") == "done" and not async_result_verified
            or async_result_verified and (
                async_route_state == "model_route_unreported" or async_text is None
            )
        )
        admission = async_job.get("admission") if isinstance(async_job.get("admission"), dict) else {}
        admission_rejected = (
            not job_id
            and async_job.get("state") == "rejected"
            and async_job.get("retryable") is True
            and async_job.get("terminal") is False
        )
        async_blocked = (
            admission_rejected and admission.get("reason") == "resource_pressure"
        )
        async_queue_limited = admission_rejected and admission.get("reason") == "queue_limit"
        if async_ok:
            async_classification = "success"
        elif not reason_available:
            async_classification = "ollama_offline" if not ollama_ready else reasoning_model_state
        elif async_blocked:
            async_classification = "blocked_resource_pressure"
        elif async_queue_limited:
            async_classification = "queue_limit"
        elif not job_id:
            async_classification = "request_failed"
        elif async_wait.get("terminal") is not True:
            async_classification = "async_not_terminal"
        elif async_terminal_failure:
            async_classification = "async_terminal_failure"
        elif not async_result_verified:
            async_classification = "async_result_not_verified"
        elif async_route_state != "available":
            async_classification = async_route_state
        elif async_text is None:
            async_classification = "async_response_not_available"
        else:
            async_classification = "response_mismatch"
        checks.append({
            "name": "live-async-job", "ok": async_ok, "job_id_present": bool(job_id),
            "status": "verified" if async_ok else "not_verified" if async_not_verified else "failed",
            "expected_response": "non_empty_response",
            "blocked": async_blocked, "retryable": async_job.get("retryable"),
            "terminal": async_result.get("terminal"),
            "wait_state": async_wait.get("state"),
            "result_state": async_result.get("state"),
            "classification": async_classification,
        })
        if not async_ok:
            errors.append("live async job smoke failed or was not verified")

        hardware = client.get("/api/hardware/gpu")
        hardware_ok = hardware.get("available") is True or hardware.get("available") is False
        checks.append({"name": "live-hardware-probe", "ok": hardware_ok, "backend": hardware.get("backend")})
        if not hardware_ok:
            errors.append("live hardware probe returned an invalid result")

        benchmark_attempted = ollama_ready and benchmark_model is not None
        benchmark = client.post("/api/benchmark/run", {
            "model": benchmark_model, "prompt": "Return a short response.", "num_tokens": 8,
        }, timeout=60) if benchmark_attempted else {}
        benchmark_ok = (
            ollama_ready and benchmark_model is not None
            and benchmark.get("success") is True
            and str(benchmark.get("model") or "").casefold() == benchmark_model.casefold()
        )
        checks.append({
            "name": "live-hardware-benchmark", "ok": benchmark_ok,
            "status": "available" if benchmark_ok else "failed" if benchmark_attempted else "not_verified",
            "model": benchmark.get("model") or benchmark_model,
            "model_state": benchmark_model_state,
            "response_quality": "not_verified",
        })
        if not benchmark_ok:
            errors.append("live hardware benchmark failed or model was not verified")

        vision_model, vision_model_state = _configured_foreground_model(status, installed_models, ("vision",))
        # Valid 64x64 RGB PNG. Tiny malformed fixtures can fail before the model
        # is reached, so keep the release probe independent of image-decoder quirks.
        image_data = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAAAfElEQVR4nNXOQREAMAjAsK7+PTMRPLhGQd7QJnESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ESJ3ES53Vg6wNShQF/fRSLfgAAAABJRU5ErkJggg=="
        )
        image_data = _live_smoke_png()
        vision_attempted = ollama_ready and vision_model is not None
        vision = client.post("/api/task/vision", {
            "prompt": "Describe this image briefly.",
            "image": "data:image/png;base64," + base64.b64encode(image_data).decode("ascii"),
            "model": vision_model,
        }, timeout=90) if vision_attempted else {}
        vision_ok = ollama_ready and vision_model is not None and vision.get("success") is True and bool(vision.get("response") or vision.get("review"))
        checks.append({
            "name": "live-vision", "ok": vision_ok,
            "status": "available" if vision_ok else "failed" if vision_attempted else "not_verified",
            "model": vision_model, "model_state": vision_model_state,
        })
        if not vision_ok:
            errors.append("live vision smoke failed")

        with tempfile.TemporaryDirectory(prefix="local-ai-hub-smoke-") as temp_dir:
            audio_path = Path(temp_dir) / "silence.wav"
            with wave.open(str(audio_path), "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(8000)
                audio.writeframes(b"\0\0" * 800)
            transcription = client.post("/api/task/transcribe", {
                "audio_path": str(audio_path),
            }, timeout=90)
        expected_silence = (
            transcription.get("engine") == "whisper-bounded-v2"
            and not str(transcription.get("text") or "").strip()
            and (
                transcription.get("success") is True
                or transcription.get("reason") == "empty_transcript"
            )
        )
        transcription_reason = transcription.get("reason")
        transcription_failure_class = (
            transcription_reason
            if isinstance(transcription_reason, str)
            and transcription_reason in {"cli_missing", "process_failed", "invalid_audio"}
            else None
        )
        transcription_failed = transcription_failure_class is not None
        transcribe_disabled = transcription_reason == "transcription_disabled"
        transcribe_ok = not transcription_failed and (
            expected_silence
            or transcribe_disabled
            or (transcription.get("success") is True and bool(str(transcription.get("text") or "").strip()))
        )
        checks.append({
            "name": "live-transcribe", "ok": transcribe_ok, "engine": transcription.get("engine"),
            "degraded": bool(transcription.get("degraded", False)),
            "classification": (
                "disabled" if transcribe_disabled and transcribe_ok
                else "expected_empty_input" if expected_silence and transcribe_ok
                else transcription_failure_class if transcription_failed
                else "success" if transcribe_ok else "request_failed"
            ),
        })
        if not transcribe_ok:
            errors.append("live transcription smoke failed")

        smoke_root = str(root.resolve())
        memory = client.coord(
            "memory_record", root=smoke_root, key="release-smoke", value="must use Git",
            scope="repository", kind="fact",
        )
        memory_ok = (
            memory.get("success") is False
            and memory.get("error") == "repository memory must be published through /api/repo/knowledge/manage"
        )
        checks.append({"name": "live-agent-state-rejects-sqlite-repository-memory", "ok": memory_ok})
        if not memory_ok:
            errors.append("repository memory did not fail closed to the Git publication workflow")
    except Exception as exc:
        errors.append(f"live smoke exception: {type(exc).__name__}")

    return {"success": not errors, "checks": checks, "errors": errors}


_CLI_HYGIENE_LIMIT = 100


def _bounded_cli_result(result: dict) -> dict:
    """Bound repetitive hygiene paths for CLI output; retain the full gate result."""
    report = dict(result)
    checks = []
    omitted: set[str] = set()
    for check in result.get("checks", []):
        if check.get("name") == "workspace-hygiene":
            violations = check.get("violations", [])
            if len(violations) > _CLI_HYGIENE_LIMIT:
                omitted.update(violations[_CLI_HYGIENE_LIMIT:])
                check = {**check, "violations": violations[:_CLI_HYGIENE_LIMIT],
                         "violation_count": len(violations), "violations_truncated": True}
        checks.append(check)
    if omitted:
        errors = result.get("errors", [])
        visible = [error for error in errors if error not in omitted]
        report.update(checks=checks, errors=visible, error_count=len(errors),
                      errors_truncated=True, omitted_error_count=len(errors) - len(visible))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate that a Local AI Hub checkout is safe to package/release.")
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root (defaults to this checkout)")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--expected-version", default=None, help="require package metadata to match this version (leading v is accepted)")
    parser.add_argument("--post-test", action="store_true", help="allow only known test/install caches while still rejecting runtime side effects")
    parser.add_argument("--allow-installed", action="store_true", help="allow managed tool environments (.venv, tool-envs, state) in live checkouts")
    parser.add_argument("--strict-tree", action="store_true", help="reject generated caches when validating a clean release tree")
    parser.add_argument("--live-smoke", action="store_true", help="also require bounded live Hub, model, async-job and Agent OS evidence")
    parser.add_argument("--bind-candidate", action="store_true", help="bind results to unchanged Git-visible checkout content")
    args = parser.parse_args(argv)
    if args.strict_tree and (args.post_test or args.allow_installed):
        parser.error("--strict-tree cannot be combined with --post-test or --allow-installed")
    root = args.root.expanduser().resolve()
    before = None
    if args.bind_candidate:
        try:
            before = candidate_identity(root)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            message = f"candidate binding failed: {type(exc).__name__}"
            if args.json:
                print(json.dumps({"success": False, "root": str(root), "checks": [], "errors": [message]}))
            else:
                print(message, file=sys.stderr)
            return 1
    result = run_checks(root, expected_version=args.expected_version, post_test=args.post_test, allow_installed=args.allow_installed, strict_tree=args.strict_tree)
    if args.live_smoke:
        live = run_live_smoke(root)
        result["live_smoke"] = live
        result["checks"] = [*result["checks"], *live["checks"]]
        result["errors"] = [*result["errors"], *live["errors"]]
        result["success"] = not result["errors"]
    if before is not None:
        try:
            unchanged = candidate_identity(root) == before
        except (OSError, ValueError, subprocess.SubprocessError):
            unchanged = False
        result["candidate"] = {**before, "unchanged": unchanged, "scope": "git-index-and-physical-visible-content"}
        if not unchanged:
            result["errors"].append("candidate changed or could not be verified during release checks")
            result["success"] = False
    report = _bounded_cli_result(result)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif result["success"]:
        print("release-check: OK")
        if before is not None:
            print(f"candidate: {before['head']} sha256:{before['sha256']}")
    else:
        print("release-check: FAILED", file=sys.stderr)
        for error in report["errors"]:
            print(f"- {error}", file=sys.stderr)
        if report.get("errors_truncated"):
            print(f"- {report['omitted_error_count']} additional workspace hygiene violations omitted", file=sys.stderr)
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
