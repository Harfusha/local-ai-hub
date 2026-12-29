"""Versioned ownership manifest for a Local AI Hub installation."""

from __future__ import annotations

import json
import hashlib
import os
import re
import stat
import tempfile
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

MANIFEST_NAME = ".local-ai-hub-install-ownership.json"
SCHEMA_VERSION = 2


def _canonical(path: Path) -> Path:
    absolute = Path(os.path.abspath(os.fspath(path)))
    if os.name != "nt" or not any(re.search(r"~[0-9]", part) for part in absolute.parts):
        return absolute

    # A runner may expose TEMP through an 8.3 alias. Match the runtime's
    # resolved spelling, without turning a junction into an accepted owner.
    for prefix in (absolute, *absolute.parents):
        if _is_link_or_reparse(prefix):
            raise ValueError("ownership path contains a link or reparse point")
    for existing in (absolute, *absolute.parents):
        try:
            before = existing.stat()
        except FileNotFoundError:
            continue
        resolved = existing.resolve(strict=True)
        after = resolved.stat()
        if (not before.st_ino or not os.path.samestat(before, after)
                or not os.path.samestat(after, existing.stat())
                or any(_is_link_or_reparse(part) for part in (resolved, *resolved.parents))):
            raise ValueError("ownership path identity changed during short name expansion")
        return resolved / absolute.relative_to(existing)
    raise ValueError("ownership path identity unavailable")


def _is_link_or_reparse(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _has_link_component(path: Path) -> bool:
    absolute = _canonical(path)
    return any(_is_link_or_reparse(component) for component in (absolute, *absolute.parents))


def _checked_external_target(path: Path) -> Path:
    target = _canonical(Path(path))
    if _has_link_component(target):
        raise ValueError(f"external target contains a link or reparse point: {target}")
    return target


def _relative_paths(paths: list[str] | None) -> list[str]:
    result: set[str] = set()
    for raw in paths or []:
        if not isinstance(raw, str) or not raw or "\x00" in raw:
            raise ValueError("managed paths must be non-empty relative strings")
        path = PurePosixPath(raw.replace("\\", "/"))
        if (not path.parts or path.is_absolute() or ":" in raw
                or any(part in {"", ".", ".."} or part.endswith((" ", ".")) for part in path.parts)):
            raise ValueError(f"unsafe managed path: {raw}")
        result.add(path.as_posix())
    return sorted(result)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _json_digest(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _digest(encoded)


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    fd, temporary_name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
        if os.name != "nt":
            path.chmod(0o600)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def _read_valid_manifest(root: Path) -> dict[str, Any] | None:
    path = root / MANIFEST_NAME
    if _has_link_component(root) or _is_link_or_reparse(path):
        raise ValueError("ownership marker and install root must not contain a link or reparse point")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("ownership marker is unreadable or invalid") from exc
    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data.get("schema_version") not in {1, SCHEMA_VERSION}
        or data.get("product") != "local-ai-hub"
        or not isinstance(data.get("install_id"), str)
        or not data["install_id"].strip()
        or data.get("install_root") != str(root)
        or not isinstance(data.get("managed_paths"), list)
        or (data.get("release_assets_sha256") is not None
            and (not isinstance(data.get("release_assets_sha256"), str)
                 or not re.fullmatch(r"[0-9a-f]{64}", data["release_assets_sha256"])))
    ):
        raise ValueError("ownership marker identity or schema is invalid")
    entries = data.get("external_ownership", [])
    if not isinstance(entries, list):
        raise ValueError("ownership marker external records are invalid")
    normalized: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("kind") not in {"text_block", "json_key", "json_list_item", "json_container", "whole_file"}:
            raise ValueError("ownership marker external record is invalid")
        target = entry.get("path")
        marker = entry.get("owner_marker")
        if (not isinstance(target, str) or not Path(target).is_absolute()
                or not isinstance(marker, dict)
                or type(entry.get("created_by_hub")) is not bool
                or not isinstance(entry.get("last_hub_written_digest"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", entry["last_hub_written_digest"])
                or (entry.get("preimage_digest") is not None
                    and (not isinstance(entry["preimage_digest"], str)
                         or not re.fullmatch(r"[0-9a-f]{64}", entry["preimage_digest"])))):
            raise ValueError("ownership marker external record is invalid")
        if entry["kind"] == "text_block":
            if (not isinstance(marker.get("begin"), str) or not marker["begin"]
                    or not isinstance(marker.get("end"), str) or not marker["end"]):
                raise ValueError("ownership marker text record is invalid")
        elif entry["kind"] == "json_key":
            if (not isinstance(marker.get("container"), str)
                    or not isinstance(marker.get("key"), str) or not marker["key"]):
                raise ValueError("ownership marker JSON record is invalid")
        elif entry["kind"] == "json_list_item":
            if (not isinstance(marker.get("container"), str)
                    or not isinstance(marker.get("item"), str) or not marker["item"]):
                raise ValueError("ownership marker JSON-list record is invalid")
        elif entry["kind"] == "whole_file":
            if marker:
                raise ValueError("whole-file ownership marker must be empty")
        elif entry["kind"] == "json_container":
            if (not isinstance(marker.get("path"), str) or marker.get("container_type") not in {"object", "list"}):
                raise ValueError("ownership marker JSON-container record is invalid")
        else:
            raise ValueError("ownership marker JSON record is invalid")
        rollback_reference = entry.get("rollback_reference")
        if rollback_reference is not None:
            if not isinstance(rollback_reference, str):
                raise ValueError("ownership marker rollback reference is invalid")
            try:
                relative = PurePosixPath(_relative_paths([rollback_reference])[0])
            except ValueError as exc:
                raise ValueError("ownership marker rollback reference is unsafe") from exc
            if len(relative.parts) != 3 or relative.parts[:2] != (".ownership", "rollback"):
                raise ValueError("ownership marker rollback reference is unsafe")
        normalized.append({**entry, "path": str(_canonical(Path(target))), "owner_marker": dict(marker)})
    data["managed_paths"] = _relative_paths(data["managed_paths"])
    data["external_ownership"] = normalized
    return data


def write_install_manifest(
    install_dir: Path, managed_paths: list[str] | None = None,
    external_ownership: list[dict[str, Any]] | None = None,
) -> Path:
    """Atomically mark an install as owned by this product, without storing secrets."""
    root = _canonical(Path(install_dir))
    if not root.is_absolute() or root == Path(root.anchor) or not root.is_dir():
        raise ValueError(f"invalid install root: {root}")
    manifest_path = root / MANIFEST_NAME
    prior = _read_valid_manifest(root)
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "product": "local-ai-hub",
        "install_id": prior["install_id"] if prior else uuid.uuid4().hex,
        "install_root": str(root),
        "managed_paths": _relative_paths(managed_paths),
        "external_ownership": external_ownership if external_ownership is not None else (prior or {}).get("external_ownership", []),
    }
    if prior and prior.get("release_assets_sha256"):
        manifest["release_assets_sha256"] = prior["release_assets_sha256"]
    _atomic_json(manifest_path, manifest)
    return manifest_path


def build_release_asset_anchor_manifest(install_dir: Path, release_assets_sha256: str) -> dict[str, Any]:
    """Return an ownership marker image anchored to the installed release asset baseline."""
    if not isinstance(release_assets_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", release_assets_sha256):
        raise ValueError("release asset baseline digest is invalid")
    root = _canonical(Path(install_dir))
    if not root.is_absolute() or root == Path(root.anchor) or _has_link_component(root):
        raise ValueError("invalid or linked install root for release asset anchor")
    if root.exists() and not root.is_dir():
        raise ValueError("install root is not a directory")
    prior = _read_valid_manifest(root) if root.is_dir() else None
    return {
        "schema_version": SCHEMA_VERSION,
        "product": "local-ai-hub",
        "install_id": prior["install_id"] if prior else uuid.uuid4().hex,
        "install_root": str(root),
        "managed_paths": _relative_paths((prior or {}).get("managed_paths", [])),
        "external_ownership": (prior or {}).get("external_ownership", []),
        "release_assets_sha256": release_assets_sha256,
    }


def adopt_external_block(
    install_dir: Path,
    path: Path,
    *,
    owner_marker: dict[str, str],
    expected_block: str,
    consent: bool,
    audit_reason: str,
) -> bool:
    """Adopt one reviewed Hub block while keeping its exact preimage for rollback."""
    if type(consent) is not bool or not consent:
        raise ValueError("explicit consent is required to adopt an external block")
    if not isinstance(audit_reason, str) or not audit_reason.strip() or len(audit_reason) > 500:
        raise ValueError("a bounded audit reason is required to adopt an external block")
    if not isinstance(expected_block, str) or not expected_block:
        raise ValueError("the reviewed external block is required")

    root = _canonical(Path(install_dir))
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    target = Path(path)
    if not target.is_absolute():
        raise ValueError("external block path must be absolute")
    target = _canonical(target)
    try:
        target.relative_to(root)
    except ValueError:
        pass
    else:
        raise ValueError("external block must be outside the install root")
    if _has_link_component(target):
        raise ValueError("external block path must not contain a link or reparse point")
    try:
        if not stat.S_ISREG(target.lstat().st_mode):
            raise ValueError("external block target must be a regular file")
        text = target.read_bytes().decode("utf-8")
    except OSError as exc:
        raise ValueError("external block target is unavailable") from exc
    except UnicodeDecodeError as exc:
        raise ValueError("external block target is not UTF-8") from exc

    begin, end = owner_marker.get("begin"), owner_marker.get("end")
    if not isinstance(begin, str) or not begin or not isinstance(end, str) or not end:
        raise ValueError("external block owner markers are invalid")
    if text.count(begin) != 1 or text.count(end) != 1 or text.index(begin) >= text.index(end):
        raise ValueError("external block must contain exactly one ordered marker pair")
    start = text.index(begin)
    stop = text.index(end) + len(end)
    block = text[start:stop]
    if block != expected_block and block.replace("\r\n", "\n") != expected_block:
        raise ValueError("external block changed since review")

    key = (str(target), begin, end)
    entries = list(prior["external_ownership"])
    matching = [entry for entry in entries if entry["kind"] == "text_block"
                and (entry["path"], entry["owner_marker"]["begin"], entry["owner_marker"]["end"]) == key]
    if len(matching) > 1:
        raise ValueError("duplicate external block ownership records")
    if matching:
        record = matching[0]
        if record["last_hub_written_digest"] == _digest(expected_block):
            return False
        raise ValueError(f"owned external block was edited: {target}")

    rollback_dir = root / ".ownership" / "rollback"
    if _has_link_component(rollback_dir):
        raise ValueError("rollback directory must not contain a link or reparse point")
    rollback_dir.mkdir(parents=True, exist_ok=True)
    rollback_name = _digest(f"{target}\0{begin}\0{end}\0{block}") + ".txt"
    rollback_path = rollback_dir / rollback_name
    created_rollback = False
    if _is_link_or_reparse(rollback_path):
        raise ValueError("existing rollback block is invalid")
    if rollback_path.exists():
        if rollback_path.read_bytes().decode("utf-8") != block:
            raise ValueError("existing rollback block is invalid")
    else:
        fd, temporary_name = tempfile.mkstemp(prefix="block.", suffix=".tmp", dir=rollback_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
                stream.write(block)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, rollback_path)
            created_rollback = True
        except BaseException:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise

    latest = target.read_bytes().decode("utf-8")
    if latest.count(begin) != 1 or latest.count(end) != 1 or latest[latest.index(begin):latest.index(end) + len(end)] != block:
        if created_rollback:
            rollback_path.unlink(missing_ok=True)
        raise ValueError("external block changed during adoption")
    entries.append({
        "path": str(target),
        "kind": "text_block",
        "owner_marker": {"begin": begin, "end": end},
        "created_by_hub": False,
        "preimage_digest": _digest(block),
        "last_hub_written_digest": _digest(expected_block),
        "rollback_reference": rollback_path.relative_to(root).as_posix(),
        "adoption_reason": audit_reason.strip(),
    })
    try:
        write_install_manifest(root, prior["managed_paths"], entries)
    except BaseException:
        if created_rollback:
            rollback_path.unlink(missing_ok=True)
        raise
    return True


def record_external_block(
    install_dir: Path, path: Path, *, kind: str, owner_marker: dict[str, str],
    preimage: str | None, postimage: str,
) -> None:
    """Record ownership of a marked text block without storing its content."""
    if kind != "text_block" or not isinstance(postimage, str):
        raise ValueError("unsupported external ownership record")
    begin, end = owner_marker.get("begin"), owner_marker.get("end")
    if not isinstance(begin, str) or not begin or not isinstance(end, str) or not end:
        raise ValueError("text block owner markers are invalid")
    if postimage.count(begin) != 1 or postimage.count(end) != 1 or postimage.index(begin) >= postimage.index(end):
        raise ValueError("postimage must contain exactly one ordered owner marker pair")
    root = _canonical(Path(install_dir))
    if not root.is_dir() or root == Path(root.anchor):
        raise ValueError("invalid install root")
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    target = _checked_external_target(path)
    key = (str(target), begin, end)
    entries = list(prior["external_ownership"])
    matching = next((entry for entry in entries if entry["kind"] == "text_block"
                     and (entry["path"], entry["owner_marker"]["begin"], entry["owner_marker"]["end"]) == key), None)
    if preimage is not None:
        if matching is None or matching["last_hub_written_digest"] != _digest(preimage):
            raise ValueError(f"unowned or edited external block: {target}")
    rollback_reference = matching.get("rollback_reference") if matching is not None else None
    preimage_digest = matching.get("preimage_digest") if matching is not None else None
    created_by_hub = matching.get("created_by_hub", True) if matching is not None else preimage is None
    if preimage is not None and matching is None:
        raise ValueError(f"unowned external block: {target}")
    if preimage is not None and matching.get("created_by_hub") is False and rollback_reference is None:
        raise ValueError(f"owned external block has no rollback reference: {target}")
    if preimage is not None and matching.get("created_by_hub") is False:
        preimage_digest = matching.get("preimage_digest")
        rollback_path = root.joinpath(*PurePosixPath(rollback_reference).parts)
        if _has_link_component(rollback_path) or not rollback_path.is_file() or not preimage_digest:
            raise ValueError(f"owned external block rollback is unavailable: {target}")
        with rollback_path.open("rb") as stream:
            actual_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual_digest != preimage_digest:
            raise ValueError(f"owned external block rollback was changed: {target}")
    elif preimage is not None and matching.get("created_by_hub") is True:
        preimage_digest = None
    if preimage is not None and rollback_reference is None and matching.get("created_by_hub") is False:
        rollback_dir = root / ".ownership" / "rollback"
        rollback_dir.mkdir(parents=True, exist_ok=True)
        rollback_name = _digest(f"{target}\0{begin}\0{end}\0{preimage}") + ".txt"
        rollback_path = rollback_dir / rollback_name
        if not rollback_path.exists():
            fd, temporary_name = tempfile.mkstemp(prefix="block.", suffix=".tmp", dir=rollback_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
                    stream.write(preimage)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary_name, rollback_path)
                if os.name != "nt":
                    rollback_path.chmod(0o600)
            except BaseException:
                try:
                    os.unlink(temporary_name)
                except OSError:
                    pass
                raise
        rollback_reference = rollback_path.relative_to(root).as_posix()
    record = {
        "path": str(target),
        "kind": kind,
        "owner_marker": {"begin": begin, "end": end},
        "created_by_hub": created_by_hub,
        "preimage_digest": preimage_digest,
        "last_hub_written_digest": _digest(postimage),
        "rollback_reference": rollback_reference,
    }
    if matching is not None and "adoption_reason" in matching:
        record["adoption_reason"] = matching["adoption_reason"]
    if matching is None:
        entries.append(record)
    else:
        entries[entries.index(matching)] = record
    write_install_manifest(root, prior["managed_paths"], entries)


def assert_external_block_writable(
    install_dir: Path, path: Path, *, owner_marker: dict[str, str], current_block: str | None,
) -> None:
    """Fail closed when a marked block is absent from ownership or was edited."""
    target = _checked_external_target(path)
    if current_block is None:
        return
    root = _canonical(Path(install_dir))
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    begin, end = owner_marker.get("begin"), owner_marker.get("end")
    for entry in prior["external_ownership"]:
        if entry["kind"] != "text_block":
            continue
        marker = entry["owner_marker"]
        if entry["path"] == str(target) and marker["begin"] == begin and marker["end"] == end:
            if entry["last_hub_written_digest"] == _digest(current_block):
                return
            raise ValueError(f"owned external block was edited: {target}")
    raise ValueError(f"external block has no ownership record: {target}")


def assert_external_json_key_writable(
    install_dir: Path, path: Path, *, container: str, key: str, current_value: Any,
    kind: str = "json_key",
) -> None:
    root = _canonical(Path(install_dir))
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    target = _checked_external_target(path)
    for entry in prior["external_ownership"]:
        marker = entry["owner_marker"]
        if (entry["kind"] == kind and entry["path"] == str(target)
                and marker["container"] == container and marker["key"] == key):
            if entry["last_hub_written_digest"] == _json_digest(current_value):
                return
            raise ValueError(f"owned external JSON key was edited: {target}#{container}.{key}")
    raise ValueError(f"external JSON key has no ownership record: {target}#{container}.{key}")


def adopt_external_json_key(
    install_dir: Path,
    path: Path,
    *,
    container: str,
    key: str,
    current_value: Any,
    consent: bool,
    audit_reason: str,
) -> bool:
    """Adopt one user JSON key after saving its exact value for rollback."""
    if type(consent) is not bool or not consent:
        raise ValueError("explicit consent is required to adopt an external JSON key")
    if not isinstance(audit_reason, str) or not audit_reason.strip() or len(audit_reason) > 500:
        raise ValueError("a bounded audit reason is required to adopt an external JSON key")
    if not isinstance(container, str) or not isinstance(key, str) or not key:
        raise ValueError("external JSON key identity is invalid")

    root = _canonical(Path(install_dir))
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    target = Path(path)
    if not target.is_absolute():
        raise ValueError("external JSON path must be absolute")
    target = _canonical(target)
    try:
        target.relative_to(root)
    except ValueError:
        pass
    else:
        raise ValueError("external JSON config must be outside the install root")
    if _has_link_component(target):
        raise ValueError("external JSON path must not contain a link or reparse point")

    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("external JSON config is unavailable or invalid") from exc
    if not isinstance(data, dict):
        raise ValueError("external JSON config must be an object")
    parent: Any = data
    for segment in container.split(".") if container else []:
        if not isinstance(parent, dict) or segment not in parent:
            raise ValueError("external JSON key changed before adoption")
        parent = parent[segment]
    if not isinstance(parent, dict) or key not in parent:
        raise ValueError("external JSON key changed before adoption")
    actual = parent[key]
    if _json_digest(actual) != _json_digest(current_value):
        raise ValueError("external JSON key changed before adoption")

    marker = {"container": container, "key": key}
    matching = [entry for entry in prior["external_ownership"]
                if entry["kind"] == "json_key" and entry["path"] == str(target)
                and entry["owner_marker"] == marker]
    if matching:
        if len(matching) != 1:
            raise ValueError("duplicate external JSON ownership records")
        assert_external_json_key_writable(
            root, target, container=container, key=key, current_value=actual,
        )
        return False

    encoded = json.dumps(actual, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    if len(encoded.encode("utf-8")) > 1024 * 1024:
        raise ValueError("external JSON rollback value exceeds the 1 MiB limit")
    rollback_dir = root / ".ownership" / "rollback"
    if _has_link_component(rollback_dir):
        raise ValueError("rollback directory must not contain a link or reparse point")
    rollback_dir.mkdir(parents=True, exist_ok=True)
    rollback_name = _digest(f"{target}\0{container}\0{key}\0{_json_digest(actual)}") + ".json"
    rollback_path = rollback_dir / rollback_name
    if _is_link_or_reparse(rollback_path):
        raise ValueError("existing JSON rollback is invalid")
    created_rollback = False
    if rollback_path.exists():
        try:
            saved = json.loads(rollback_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("existing JSON rollback is invalid") from exc
        if _json_digest(saved) != _json_digest(actual):
            raise ValueError("existing JSON rollback is invalid")
    else:
        fd, temporary_name = tempfile.mkstemp(prefix="json.", suffix=".tmp", dir=rollback_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, rollback_path)
            created_rollback = True
        except BaseException:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise

    try:
        latest_data = json.loads(target.read_text(encoding="utf-8"))
        latest_parent: Any = latest_data
        for segment in container.split(".") if container else []:
            latest_parent = latest_parent.get(segment) if isinstance(latest_parent, dict) else None
        if (not isinstance(latest_parent, dict) or key not in latest_parent
                or _json_digest(latest_parent[key]) != _json_digest(actual)):
            raise ValueError("external JSON key changed during adoption")
        entries = list(prior["external_ownership"])
        value_digest = _json_digest(actual)
        entries.append({
            "path": str(target), "kind": "json_key", "owner_marker": marker,
            "created_by_hub": False, "preimage_digest": value_digest,
            "last_hub_written_digest": value_digest,
            "rollback_reference": rollback_path.relative_to(root).as_posix(),
            "adoption_reason": audit_reason.strip(),
        })
        write_install_manifest(root, prior["managed_paths"], entries)
    except BaseException:
        if created_rollback:
            rollback_path.unlink(missing_ok=True)
        raise
    return True


def record_external_json_key(
    install_dir: Path, path: Path, *, container: str, key: str,
    preimage: Any | None, postimage: Any, kind: str = "json_key",
) -> None:
    root = _canonical(Path(install_dir))
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    target = _checked_external_target(path)
    key_id = (str(target), container, key)
    entries = list(prior["external_ownership"])
    matching = next((entry for entry in entries if entry["kind"] == kind
                     and (entry["path"], entry["owner_marker"]["container"], entry["owner_marker"]["key"]) == key_id), None)
    if preimage is not None and (matching is None or matching["last_hub_written_digest"] != _json_digest(preimage)):
        raise ValueError(f"unowned or edited external JSON key: {target}#{container}.{key}")
    if preimage is not None and matching is not None and matching.get("created_by_hub") is False:
        reference = matching.get("rollback_reference")
        if not reference or not matching.get("preimage_digest"):
            raise ValueError(f"owned external JSON rollback is unavailable: {target}")
        rollback_path = root.joinpath(*PurePosixPath(reference).parts)
        if _has_link_component(rollback_path) or not rollback_path.is_file():
            raise ValueError(f"owned external JSON rollback is unavailable: {target}")
        try:
            with rollback_path.open("rb") as stream:
                saved = stream.read(1024 * 1024 + 1)
            if len(saved) > 1024 * 1024 or _json_digest(json.loads(saved.decode("utf-8"))) != matching["preimage_digest"]:
                raise ValueError("rollback digest mismatch")
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise ValueError(f"owned external JSON rollback was changed: {target}") from exc
    record = {
        "path": str(target),
        "kind": kind,
        "owner_marker": {"container": container, "key": key},
        "created_by_hub": matching.get("created_by_hub", True) if matching else preimage is None,
        "preimage_digest": matching.get("preimage_digest") if matching else None,
        "last_hub_written_digest": _json_digest(postimage),
        "rollback_reference": matching.get("rollback_reference") if matching else None,
    }
    if matching is not None and "adoption_reason" in matching:
        record["adoption_reason"] = matching["adoption_reason"]
    if matching is None:
        entries.append(record)
    else:
        entries[entries.index(matching)] = record
    write_install_manifest(root, prior["managed_paths"], entries)


def record_external_json_list_item(
    install_dir: Path, path: Path, *, container: str, item: str,
) -> None:
    """Record a Hub-added string in a JSON list without claiming other list items."""
    root = _canonical(Path(install_dir))
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    target = _checked_external_target(path)
    marker = {"container": container, "item": item}
    key_id = (str(target), container, item)
    entries = list(prior["external_ownership"])
    matching = next((entry for entry in entries if entry["kind"] == "json_list_item"
                     and (entry["path"], entry["owner_marker"]["container"], entry["owner_marker"]["item"]) == key_id), None)
    record = {
        "path": str(target), "kind": "json_list_item", "owner_marker": marker,
        "created_by_hub": matching.get("created_by_hub", True) if matching else True,
        "preimage_digest": matching.get("preimage_digest") if matching else None,
        "last_hub_written_digest": _json_digest(item),
        "rollback_reference": matching.get("rollback_reference") if matching else None,
    }
    if matching is None:
        entries.append(record)
    else:
        entries[entries.index(matching)] = record
    write_install_manifest(root, prior["managed_paths"], entries)


def record_external_json_container(install_dir: Path, path: Path, *, container_path: str, container_type: str) -> None:
    if container_type not in {"object", "list"}:
        raise ValueError("unsupported JSON container type")
    root = _canonical(Path(install_dir))
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    target = _checked_external_target(path)
    marker = {"path": container_path, "container_type": container_type}
    key_id = (str(target), container_path, container_type)
    entries = list(prior["external_ownership"])
    matching = next((entry for entry in entries if entry["kind"] == "json_container"
                     and (entry["path"], entry["owner_marker"]["path"], entry["owner_marker"]["container_type"]) == key_id), None)
    record = {
        "path": str(target), "kind": "json_container", "owner_marker": marker,
        "created_by_hub": True, "preimage_digest": None,
        "last_hub_written_digest": _json_digest({} if container_type == "object" else []),
        "rollback_reference": None,
    }
    if matching is None:
        entries.append(record)
    else:
        entries[entries.index(matching)] = record
    write_install_manifest(root, prior["managed_paths"], entries)


def assert_external_file_writable(install_dir: Path, path: Path, current_text: str | bytes) -> None:
    root = _canonical(Path(install_dir))
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    target = _checked_external_target(path)
    for entry in prior["external_ownership"]:
        if entry["kind"] == "whole_file" and entry["path"] == str(target):
            current_digest = hashlib.sha256(current_text).hexdigest() if isinstance(current_text, bytes) else _digest(current_text)
            if entry["last_hub_written_digest"] == current_digest:
                return
            raise ValueError(f"owned external file was edited: {target}")
    raise ValueError(f"external file has no ownership record: {target}")


def record_external_file(install_dir: Path, path: Path, content: str | bytes) -> None:
    root = _canonical(Path(install_dir))
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    target = _checked_external_target(path)
    entries = list(prior["external_ownership"])
    matching = next((entry for entry in entries if entry["kind"] == "whole_file" and entry["path"] == str(target)), None)
    content_digest = hashlib.sha256(content).hexdigest() if isinstance(content, bytes) else _digest(content)
    record = {
        "path": str(target), "kind": "whole_file", "owner_marker": {},
        "created_by_hub": matching.get("created_by_hub", True) if matching else True,
        "preimage_digest": matching.get("preimage_digest") if matching else None,
        "last_hub_written_digest": content_digest,
        "rollback_reference": matching.get("rollback_reference") if matching else None,
    }
    if matching is None:
        entries.append(record)
    else:
        entries[entries.index(matching)] = record
    write_install_manifest(root, prior["managed_paths"], entries)


def forget_external_record(install_dir: Path, path: Path, *, kind: str, owner_marker: dict[str, str]) -> None:
    root = _canonical(Path(install_dir))
    prior = _read_valid_manifest(root)
    if prior is None:
        raise ValueError("ownership marker is missing")
    target = _canonical(Path(path))
    entries = [
        entry for entry in prior["external_ownership"]
        if not (entry["kind"] == kind and entry["path"] == str(target)
                and entry["owner_marker"] == owner_marker)
    ]
    if len(entries) != len(prior["external_ownership"]):
        write_install_manifest(root, prior["managed_paths"], entries)


def read_install_manifest(install_dir: Path) -> dict[str, Any]:
    root = _canonical(Path(install_dir))
    manifest_path = root / MANIFEST_NAME
    if manifest_path.is_symlink():
        raise ValueError("ownership marker must not be a symlink or reparse point")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError("ownership marker is missing") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("ownership marker is unreadable or invalid") from exc
    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data.get("schema_version") not in {1, SCHEMA_VERSION}
        or data.get("product") != "local-ai-hub"
        or not isinstance(data.get("install_id"), str)
        or not data["install_id"].strip()
        or data.get("install_root") != str(root)
        or not isinstance(data.get("managed_paths"), list)
    ):
        raise ValueError("ownership marker identity or schema is invalid")
    validated = _read_valid_manifest(root)
    if validated is None:
        raise ValueError("ownership marker is missing")
    return validated


STATE_OWNER_MANIFEST_NAME = ".local-ai-hub-state-owner.json"
STATE_OWNER_SCHEMA_VERSION = 1


def read_state_owner_manifest(state_dir: Path) -> dict[str, Any] | None:
    """Read the state directory's owner marker; missing ownership stays unclaimed."""
    state_root = _canonical(Path(state_dir))
    if not state_root.is_absolute() or state_root == Path(state_root.anchor):
        raise ValueError(f"invalid state directory: {state_root}")
    if _has_link_component(state_root):
        raise ValueError("state directory must not contain a link or reparse point")
    if not state_root.exists():
        return None
    if not state_root.is_dir():
        raise ValueError("state directory is not a directory")

    marker_path = state_root / STATE_OWNER_MANIFEST_NAME
    if _is_link_or_reparse(marker_path):
        raise ValueError("state owner marker must not be a link or reparse point")
    if not marker_path.exists():
        return None
    try:
        if not stat.S_ISREG(marker_path.lstat().st_mode):
            raise ValueError("state owner marker is not a regular file")
        data = json.loads(marker_path.read_text(encoding="utf-8"))
    except ValueError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("state owner marker is unreadable or invalid") from exc

    expected_fields = {"schema_version", "product", "state_dir", "install_id", "install_root"}
    if not isinstance(data, dict) or set(data) != expected_fields:
        raise ValueError("state owner marker fields are invalid")
    if (type(data["schema_version"]) is not int
            or data["schema_version"] != STATE_OWNER_SCHEMA_VERSION
            or data["product"] != "local-ai-hub"):
        raise ValueError("state owner marker product or schema is invalid")
    if not isinstance(data["install_id"], str) or not data["install_id"].strip():
        raise ValueError("state owner marker install identity is invalid")

    for field in ("state_dir", "install_root"):
        value = data[field]
        if not isinstance(value, str) or not value:
            raise ValueError(f"state owner marker {field} is invalid")
        path = _canonical(Path(value))
        if (not path.is_absolute() or path == Path(path.anchor) or str(path) != value
                or _has_link_component(path)):
            raise ValueError(f"state owner marker {field} is not a canonical unlinked path")
    if data["state_dir"] != str(state_root):
        raise ValueError("state owner marker does not identify this state directory")
    install_manifest = read_install_manifest(Path(data["install_root"]))
    if (install_manifest["install_id"] != data["install_id"]
            or install_manifest["install_root"] != data["install_root"]):
        raise ValueError("state owner marker does not match the install ownership marker")
    return data


def write_state_owner_manifest(state_dir: Path, install_dir: Path) -> Path:
    """Claim empty state or rewrite its matching marker; no runtime or concurrency guard."""
    install_root = _canonical(Path(install_dir))
    if (not install_root.is_absolute() or install_root == Path(install_root.anchor)
            or not install_root.is_dir() or _has_link_component(install_root)):
        raise ValueError(f"invalid install root: {install_root}")
    install_manifest = read_install_manifest(install_root)
    if install_manifest["install_root"] != str(install_root):
        raise ValueError("install ownership marker does not identify this install root")

    state_root = _canonical(Path(state_dir))
    if not state_root.is_absolute() or state_root == Path(state_root.anchor):
        raise ValueError(f"invalid state directory: {state_root}")
    if _has_link_component(state_root):
        raise ValueError("state directory must not contain a link or reparse point")
    try:
        state_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError("state directory is unavailable") from exc
    if not state_root.is_dir() or _has_link_component(state_root):
        raise ValueError("state directory is not a safe directory")

    marker_path = state_root / STATE_OWNER_MANIFEST_NAME
    if _is_link_or_reparse(marker_path):
        raise ValueError("state owner marker must not be a link or reparse point")
    prior = read_state_owner_manifest(state_root)
    record = {
        "schema_version": STATE_OWNER_SCHEMA_VERSION,
        "product": "local-ai-hub",
        "state_dir": str(state_root),
        "install_id": install_manifest["install_id"],
        "install_root": str(install_root),
    }
    if prior is None:
        try:
            existing = next(state_root.iterdir(), None)
        except OSError as exc:
            raise ValueError("state directory contents are unavailable") from exc
        if existing is not None:
            raise ValueError("state directory is not empty and has no owner marker")
    elif (prior["install_id"] != record["install_id"]
            or prior["install_root"] != record["install_root"]):
        raise ValueError("state directory is owned by a different installation")

    _atomic_json(marker_path, record)
    return marker_path
