"""Read-only inspection of a same-version Local AI Hub wheel candidate.

This does not install, stop services, or authorize activation. The caller must
provide the candidate digest independently of the wheel. Results are snapshots;
an installer must revalidate them immediately before any mutation.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

PACKAGE = "local_ai_hub"
BROWSER_DATA = frozenset({"background.js", "capture.js", "manifest.json", "offscreen.html",
                          "offscreen.js", "popup.html", "popup.js", "README.md"})
MAX_FILES = 10000
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class PreflightError(ValueError):
    """Evidence is unsafe, incomplete, or incompatible."""


def _inspect(path: Path, *, directory: bool = False) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError as exc:
        raise PreflightError(f"cannot inspect {path}: {exc}") from exc
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & REPARSE:
        raise PreflightError(f"link or reparse point: {path}")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise PreflightError(f"not a directory: {path}")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise PreflightError(f"not a single-link regular file: {path}")
    return info


def _absolute(path: Path, *, directory: bool) -> Path:
    if not path.is_absolute() or ".." in path.parts:
        raise PreflightError(f"absolute path without parent traversal required: {path}")
    for parent in reversed(path.parents):
        _inspect(parent, directory=True)
    _inspect(path, directory=directory)
    return path


def _read(path: Path, limit: int = MAX_FILE) -> bytes:
    info = _inspect(path)
    if info.st_size > limit:
        raise PreflightError(f"file exceeds limit: {path}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) != info.st_size:
        raise PreflightError(f"file changed during inspection: {path}")
    return data


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _record_hash(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")


def _name(name: str) -> str:
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if (not name or "\\" in name or ":" in name or "\x00" in name
            or any(part in {"", ".", ".."} or part.endswith((" ", "."))
                   or part.split(".", 1)[0].upper() in reserved for part in name.split("/"))
            or PurePosixPath(name).is_absolute()):
        raise PreflightError(f"unsafe archive or record path: {name!r}")
    return name


def _records(data: bytes) -> dict[str, tuple[str, str]]:
    result: dict[str, tuple[str, str]] = {}
    try:
        for row in csv.reader(io.StringIO(data.decode("utf-8"))):
            if len(row) != 3 or row[0] in result or len(result) >= MAX_FILES:
                raise PreflightError("invalid or duplicate RECORD entry")
            result[row[0]] = (row[1], row[2])
    except (UnicodeError, csv.Error) as exc:
        raise PreflightError("invalid RECORD") from exc
    return result


def _wheel(path: Path, expected: str) -> tuple[dict[str, bytes], str]:
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise PreflightError("expected SHA-256 must be 64 hexadecimal characters")
    data = _read(path, MAX_TOTAL)
    if _digest(data) != expected.lower():
        raise PreflightError("wheel SHA-256 mismatch")
    files: dict[str, bytes] = {}
    folded: set[str] = set()
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_FILES:
                raise PreflightError("too many wheel entries")
            for entry in entries:
                name = _name(entry.filename.rstrip("/") if entry.is_dir() else entry.filename)
                mode = entry.external_attr >> 16
                if stat.S_ISLNK(mode) or entry.flag_bits & 1:
                    raise PreflightError(f"linked or encrypted wheel entry: {name}")
                if name.casefold() in folded:
                    raise PreflightError(f"duplicate wheel entry: {name}")
                folded.add(name.casefold())
                if entry.is_dir():
                    continue
                total += entry.file_size
                if entry.file_size > MAX_FILE or total > MAX_TOTAL:
                    raise PreflightError("wheel exceeds uncompressed size limit")
                files[name] = archive.read(entry)
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
        raise PreflightError(f"invalid wheel: {exc}") from exc
    metadata_dirs = {n.split("/")[0] for n in files if n.split("/")[0].endswith(".dist-info")}
    if len(metadata_dirs) != 1:
        raise PreflightError("wheel must have exactly one dist-info directory")
    dist = metadata_dirs.pop()
    data_prefix = dist.removesuffix(".dist-info") + ".data/data/browser_bridge/"
    for name in files:
        if not (name.startswith(PACKAGE + "/") or name.startswith(dist + "/")
                or (name.startswith(data_prefix) and name[len(data_prefix):] in BROWSER_DATA)):
            raise PreflightError(f"unsupported wheel payload: {name}")
    try:
        records = _records(files[dist + "/RECORD"])
        if set(records) != set(files):
            raise PreflightError("wheel RECORD does not cover exactly its files")
        for name, payload in files.items():
            digest, size = records[name]
            if name == dist + "/RECORD":
                if digest or size:
                    raise PreflightError("wheel RECORD self-entry must be unhashed")
            elif digest != _record_hash(payload) or size != str(len(payload)):
                raise PreflightError(f"wheel RECORD mismatch: {name}")
        wheel = BytesParser().parsebytes(files[dist + "/WHEEL"])
        if wheel.get("Root-Is-Purelib", "").lower() != "true" or wheel.get_all("Tag") != ["py3-none-any"]:
            raise PreflightError("only py3-none-any pure wheels are supported")
        meta = BytesParser().parsebytes(files[dist + "/METADATA"])
        if re.sub(r"[-_.]+", "-", meta.get("Name", "")).lower() != "local-ai-hub" or not meta.get("Version"):
            raise PreflightError("unexpected wheel distribution identity")
        version = meta["Version"]
        if not re.fullmatch(r"[A-Za-z0-9_.+!]+", version) or dist.lower() != f"local_ai_hub-{version}.dist-info".lower():
            raise PreflightError("wheel dist-info name does not match distribution identity")
    except KeyError as exc:
        raise PreflightError(f"missing wheel metadata: {exc}") from exc
    return files, dist


def _tree(root: Path) -> dict[str, bytes]:
    _absolute(root, directory=True)
    files: dict[str, bytes] = {}
    pending = [root]
    total = count = 0
    while pending:
        directory = pending.pop()
        for path in directory.iterdir():
            count += 1
            if count > MAX_FILES:
                raise PreflightError("package tree exceeds entry limit")
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & REPARSE:
                raise PreflightError(f"linked package path: {path}")
            if stat.S_ISDIR(info.st_mode):
                if path.name != "__pycache__":
                    pending.append(path)
                continue
            if path.suffix == ".pyc":
                continue
            total += info.st_size
            if total > MAX_TOTAL:
                raise PreflightError("package tree exceeds size limit")
            files[path.relative_to(root).as_posix()] = _read(path)
    return files


def _dirty_source(root: Path) -> list[str]:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    def git(*args: str) -> bytes:
        try:
            result = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                                    timeout=10, check=True, env=env)
        except (OSError, subprocess.SubprocessError) as exc:
            raise PreflightError("cannot verify source Git ownership") from exc
        if len(result.stdout) > 1024 * 1024:
            raise PreflightError("Git status exceeds output limit")
        return result.stdout
    top = Path(os.fsdecode(git("rev-parse", "--show-toplevel").strip()))
    if top != root:
        raise PreflightError("source root is not the Git worktree root")
    status = git("status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all",
                 "--", "src/local_ai_hub", "pyproject.toml", "browser_bridge")
    return [os.fsdecode(item) for item in status.split(b"\0") if item]


def _overlay(snapshot: Path, workspace: Path, manifest: Path, expected: str) -> set[str]:
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise PreflightError("overlay manifest SHA-256 must be 64 hexadecimal characters")
    raw = _read(_absolute(manifest, directory=False), 1024 * 1024)
    if _digest(raw) != expected.lower():
        raise PreflightError("overlay manifest SHA-256 mismatch")

    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise PreflightError("duplicate overlay manifest key")
            result[key] = value
        return result

    entries = json.loads(raw, object_pairs_hook=unique_pairs)
    if not isinstance(entries, dict) or not entries or len(entries) > MAX_FILES:
        raise PreflightError("overlay manifest must be a nonempty bounded path/hash object")
    folded = set()
    total = 0
    for name, digest in entries.items():
        _name(name)
        if name.casefold() in folded or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise PreflightError(f"invalid overlay manifest entry: {name}")
        folded.add(name.casefold())
        for root in (snapshot, workspace):
            data = _read(_absolute(root / name, directory=False))
            total += len(data)
            if total > 2 * MAX_TOTAL:
                raise PreflightError("overlay exceeds size limit")
            if _digest(data) != digest:
                raise PreflightError(f"overlay does not match snapshot and workspace: {name}")
    return set(entries)


def _workspace_differences(snapshot: Path, workspace: Path, overlay: set[str]) -> list[str]:
    """Compare only candidate-relevant source paths; report other changes as warnings."""
    differences = []
    for subtree in ("src/" + PACKAGE, "browser_bridge"):
        left = _tree(snapshot / subtree)
        right = _tree(workspace / subtree)
        differences.extend(f"{subtree}/{name}" for name in left.keys() | right.keys()
                           if left.get(name) != right.get(name))
    if _read(snapshot / "pyproject.toml") != _read(workspace / "pyproject.toml"):
        differences.append("pyproject.toml")
    return sorted(set(differences) - overlay)


def inspect_candidate(source: Path, install: Path, site: Path, wheel: Path, sha256: str, *,
                      workspace: Path | None = None, overlay_manifest: Path | None = None,
                      overlay_sha256: str | None = None) -> dict:
    """Return bounded evidence. No writes or runtime calls."""
    blockers: list[str] = []
    report: dict = {"activation_authorized": False, "source_replacement_authorized": False,
                    "blockers": blockers, "warnings": []}
    try:
        source = _absolute(source, directory=True)
        install = _absolute(install, directory=True)
        site = _absolute(site, directory=True)
        wheel = _absolute(wheel, directory=False)
        venv = install / ".venv"
        windows_site = venv / "Lib" / "site-packages"
        posix_site = venv / "lib" / f"python{os.sys.version_info.major}.{os.sys.version_info.minor}" / "site-packages"
        if site not in (windows_site, posix_site):
            raise PreflightError("site-packages must be the installation .venv package directory")
        _read(venv / "pyvenv.cfg", 65536)
        marker = json.loads(_read(install / ".local-ai-hub-install-ownership.json", 65536))
        if (not isinstance(marker, dict) or type(marker.get("schema_version")) is not int
                or marker["schema_version"] not in (1, 2) or marker.get("product") != "local-ai-hub"
                or marker.get("install_root") != str(install) or not isinstance(marker.get("install_id"), str)
                or not marker["install_id"].strip() or not isinstance(marker.get("managed_paths"), list)):
            raise PreflightError("invalid installation ownership identity")
        report["install_id"] = marker["install_id"]
        files, dist = _wheel(wheel, sha256)
        candidate = BytesParser().parsebytes(files[dist + "/METADATA"])
        project_file = tomllib.loads(_read(source / "pyproject.toml").decode("utf-8"))
        project = project_file["project"]
        if project.get("name") != "local-ai-hub" or project.get("version") != candidate["Version"]:
            blockers.append("candidate version differs from source project")
        report["candidate_version"] = candidate["Version"]
        snapshot_mode = any(value is not None for value in (workspace, overlay_manifest, overlay_sha256))
        report["mode"] = "snapshot" if snapshot_mode else "clean"
        if snapshot_mode:
            if workspace is None or overlay_manifest is None or overlay_sha256 is None:
                raise PreflightError("snapshot mode requires workspace, overlay manifest, and manifest SHA-256")
            workspace = _absolute(workspace, directory=True)
            if workspace == source or workspace.is_relative_to(source):
                raise PreflightError("snapshot and workspace must be distinct roots")
            overlay = _overlay(source, workspace, overlay_manifest, overlay_sha256)
            report["verified_overlay_count"] = len(overlay)
            differences = _workspace_differences(source, workspace, overlay)
            report["non_overlay_difference_count"] = len(differences)
            report["non_overlay_difference_sample"] = differences[:20]
            if differences:
                report["warnings"].append("workspace differs outside the verified overlay; snapshot is not the workspace")
            dirty = _dirty_source(workspace)
            if dirty:
                report["warnings"].append("workspace has Git changes in candidate-relevant paths")
        else:
            dirty = _dirty_source(source)
            if dirty:
                blockers.append("source package, browser data, or project metadata has Git changes")
        report["dirty_source_count"] = len(dirty)
        report["dirty_source_sample"] = dirty[:20]
        source_files = _tree(source / "src" / PACKAGE)
        package_files = {n[len(PACKAGE) + 1:]: data for n, data in files.items() if n.startswith(PACKAGE + "/")}
        if not package_files:
            raise PreflightError("wheel has no package files")
        source_diff = sorted(n for n in source_files.keys() | package_files.keys() if source_files.get(n) != package_files.get(n))
        report["source_mismatch_count"] = len(source_diff)
        report["source_mismatch_sample"] = source_diff[:20]
        if source_diff:
            blockers.append("wheel package differs from current source package")
        installed_dist = site / dist
        _absolute(installed_dist, directory=True)
        meta = BytesParser().parsebytes(_read(installed_dist / "METADATA"))
        if meta["Name"] != candidate["Name"] or meta["Version"] != candidate["Version"]:
            blockers.append("installed distribution identity or version differs")
        for field in ("Requires-Python", "Requires-Dist"):
            if sorted(meta.get_all(field, [])) != sorted(candidate.get_all(field, [])):
                blockers.append(f"installed {field} differs; dependency changes unsupported")
        records = _records(_read(installed_dist / "RECORD"))
        declared_data = project_file.get("tool", {}).get("setuptools", {}).get("data-files", {})
        prefix = dist.removesuffix(".dist-info") + ".data/data/browser_bridge/"
        wheel_data = {n[len(prefix):]: data for n, data in files.items() if n.startswith(prefix)}
        if declared_data:
            expected = {"browser_bridge/" + name for name in BROWSER_DATA}
            if (set(declared_data) != {"browser_bridge"}
                    or not isinstance(declared_data["browser_bridge"], list)
                    or len(declared_data["browser_bridge"]) != len(expected)
                    or set(declared_data["browser_bridge"]) != expected):
                raise PreflightError("unsupported source data-files declaration")
            if set(wheel_data) != set(BROWSER_DATA):
                blockers.append("wheel browser data differs from source declaration")
        elif wheel_data:
            blockers.append("wheel browser data has no source declaration")
        data_mismatches = []
        for name, payload in wheel_data.items():
            source_path = _absolute(source / "browser_bridge" / name, directory=False)
            installed_path = venv / "browser_bridge" / name
            if _read(source_path) != payload:
                data_mismatches.append(f"source:{name}")
            try:
                _absolute(installed_path, directory=False)
                installed_data = _read(installed_path)
                record_name = os.path.relpath(installed_path, site).replace("\\", "/")
                if records.get(record_name) != (_record_hash(installed_data), str(len(installed_data))):
                    data_mismatches.append(f"ownership:{name}")
                if installed_data != payload:
                    data_mismatches.append(f"installed:{name}")
            except PreflightError:
                data_mismatches.append(f"missing-or-unsafe:{name}")
        report["browser_data_count"] = len(wheel_data)
        report["browser_data_mismatch_count"] = len(data_mismatches)
        if data_mismatches:
            report["browser_data_mismatch_sample"] = sorted(data_mismatches)[:20]
            blockers.append("browser data differs from source or installed owned files")
        installed_files = _tree(site / PACKAGE)
        unowned = []
        for name, payload in installed_files.items():
            record = records.get(PACKAGE + "/" + name)
            if record != (_record_hash(payload), str(len(payload))):
                unowned.append(name)
        for name in records:
            if name.startswith(PACKAGE + "/") and not name.endswith(".pyc") and name[len(PACKAGE) + 1:] not in installed_files:
                unowned.append(name)
        if unowned:
            blockers.append("installed package has unowned, modified, or missing files")
        report["ownership_mismatch_count"] = len(unowned)
        report["ownership_mismatch_sample"] = sorted(unowned)[:20]
        changes = sorted(n for n in installed_files.keys() | package_files.keys() if installed_files.get(n) != package_files.get(n))
        report["changed_package_count"] = len(changes)
        report["changed_package_sample"] = changes[:20]
        for name in ("WHEEL", "entry_points.txt"):
            candidate_bytes = files.get(dist + "/" + name)
            installed_path = installed_dist / name
            installed_bytes = _read(installed_path) if installed_path.exists() else None
            if installed_bytes != candidate_bytes:
                blockers.append(f"installed {name} differs; metadata change unsupported")
    except (PreflightError, OSError, UnicodeError, ValueError, KeyError) as exc:
        blockers.append(str(exc))
    report["preflight_ok"] = not blockers
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("source", "install", "site", "wheel"):
        parser.add_argument("--" + option, required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--workspace", type=Path, help="explicit checkout root for snapshot mode")
    parser.add_argument("--overlay-manifest", type=Path, help="JSON path-to-SHA256 map for snapshot mode")
    parser.add_argument("--overlay-sha256", help="independently pinned overlay manifest SHA-256")
    args = parser.parse_args()
    report = inspect_candidate(args.source, args.install, args.site, args.wheel, args.sha256,
                               workspace=args.workspace, overlay_manifest=args.overlay_manifest,
                               overlay_sha256=args.overlay_sha256)
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return 0 if report["preflight_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
