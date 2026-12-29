"""One-time setup/update proof for the retired Codex transport marker writer.

The old setup wrote a plugin marker after the globally owned generation had
already been sealed. Do not repair a locally edited plugin, or accept an
alternate runtime contract. Return only the two exact, provably owned old
preimages for the current generator/update transaction.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import copy
import tempfile
import tomllib
from pathlib import Path
from typing import Callable

from local_ai_hub.file_locks import replace_with_windows_retry
from tools.install_ownership import (
    assert_external_block_writable, assert_external_json_key_writable, forget_external_record,
    read_install_manifest, record_external_block, record_external_json_key,
)

from tools.update_transaction import _has_link_component
from tools.verify_agent_handshake import verified_plugin_generation

CODEX_PLUGIN = "plugins/codex/local-ai-hub"
CODEX_MCP = CODEX_PLUGIN + "/mcp.json"
CODEX_MARKER = CODEX_PLUGIN + "/capability-generation.json"
GLOBAL_MARKER = "generated/capability-generation.json"

# Exact retired shipped stdio byte representation, not a second runtime
# route. Only this migration compares it to prove an old setup write.
_LEGACY_CODEX_STDIO = "{\n  \"$schema\": \"https://agent-plugins.org/schemas/1.0.0/mcp.schema.json\",\n  \"mcpServers\": {\n    \"local-ai\": {\n      \"type\": \"stdio\",\n      \"command\": \"python\",\n      \"args\": [\"${PLUGIN_ROOT}/scripts/run_hub.py\", \"mcp_server\"],\n      \"env\": {\n        \"LOCAL_AI_AGENT\": \"codex\",\n        \"LOCAL_AI_AGENT_PROFILE\": \"codex\"\n      }\n    }\n  }\n}\n".encode("utf-8")


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _compact(value: object, *, sort_keys: bool = False) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=sort_keys, separators=(",", ":")).encode("utf-8")


def _bounded_regular(path: Path, limit: int) -> bytes:
    if _has_link_component(path):
        raise ValueError("linked provider generation evidence")
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
        raise ValueError("provider generation evidence is not a bounded regular file")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(before, opened) or opened.st_size != before.st_size:
            raise ValueError("provider generation evidence changed while opening")
        raw = stream.read(before.st_size + 1)
        after = os.fstat(stream.fileno())
    final = path.lstat()
    if (len(raw) != before.st_size or not os.path.samestat(opened, after)
            or not os.path.samestat(opened, final) or opened.st_size != after.st_size
            or opened.st_size != final.st_size or opened.st_mtime_ns != after.st_mtime_ns
            or opened.st_mtime_ns != final.st_mtime_ns or _has_link_component(path)):
        raise ValueError("provider generation evidence changed during read")
    return raw


def legacy_codex_transport_preimages(install_dir: Path) -> dict[str, bytes]:
    """Prove the old setup-owned marker pair without changing a live file.

    Empty means the legacy defect was not observed. A mismatching marker must
    be the exact former writer output, bound to the exact prior global marker
    digest and all its generated files. Everything else remains a conflict.
    """
    root = Path(install_dir).absolute()
    global_path = root / GLOBAL_MARKER
    if not global_path.exists() and not global_path.is_symlink():
        return {}
    raw_global = _bounded_regular(global_path, 4 * 1024 * 1024)
    manifest = json.loads(raw_global)
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, dict) or CODEX_MARKER not in files or CODEX_MCP in files:
        return {}
    identity = {key: manifest.get(key) for key in ("generator_contract", "capability_generation", "files")}
    expected_id = _digest((json.dumps(identity, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    if (type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1
            or type(manifest.get("generator_contract")) is not int or manifest["generator_contract"] != 2
            or not isinstance(manifest.get("capability_generation"), str)
            or manifest.get("generation_id") != expected_id):
        raise ValueError("invalid prior global generation; Codex migration refused")
    marker_bytes = _bounded_regular(root / CODEX_MARKER, 1024 * 1024)
    if _digest(marker_bytes) == files[CODEX_MARKER]:
        return {}
    marker, detail = verified_plugin_generation(root / CODEX_PLUGIN)
    if marker is None or marker["capability_generation"] != manifest["capability_generation"]:
        raise ValueError(f"unverified prior Codex plugin generation; migration refused: {detail}")
    # The retired writer used compact sorted JSON and a trailing newline.
    if marker_bytes != (json.dumps(marker, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8"):
        raise ValueError("Codex marker is not the exact retired setup format; migration refused")
    original_files = {name: digest for name, digest in sorted(marker["files"].items()) if name != "mcp.json"}
    if not original_files or any(files.get(CODEX_PLUGIN + "/" + name) != digest for name, digest in original_files.items()):
        raise ValueError("Codex marker includes a foreign generated payload; migration refused")
    original_basis = {
        "schema_version": 1,
        "capability_generation": marker["capability_generation"],
        "generator_contract": 2,
        "files": original_files,
    }
    original = _compact({**original_basis, "content_id": _digest(_compact(original_basis, sort_keys=True))}) + b"\n"
    if _digest(original) != files[CODEX_MARKER]:
        raise ValueError("Codex marker does not reconstruct the prior owned generation; migration refused")
    mcp_bytes = _bounded_regular(root / CODEX_MCP, 1024 * 1024)
    if "mcp.json" in marker["files"]:
        if _digest(mcp_bytes) != marker["files"]["mcp.json"]:
            raise ValueError("Codex transport changed after marker verification")
        configured = json.loads(mcp_bytes)
        servers = configured.get("mcpServers") if isinstance(configured, dict) else None
        route = servers.get("local-ai") if isinstance(servers, dict) else None
        url = route.get("url") if isinstance(route, dict) else None
        match = re.fullmatch(r"http://127\.0\.0\.1:(\d{1,5})/mcp", url) if isinstance(url, str) else None
        if not match or not 1 <= int(match.group(1)) <= 65535:
            raise ValueError("legacy Codex transport is not an exact loopback HTTP route")
        old_config = json.loads(_LEGACY_CODEX_STDIO)
        old_config["mcpServers"]["local-ai"] = {"type": "streamable-http", "url": url}
        expected = (json.dumps(old_config, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if mcp_bytes != expected:
            raise ValueError("Codex transport is not the exact retired setup output; migration refused")
    elif mcp_bytes != _LEGACY_CODEX_STDIO:
        raise ValueError("unowned Codex stdio manifest differs from the retired shipped bytes")
    # Keep these exact two bytes as the only migration authority. The caller
    # rechecks them before publication/swap; do not mutate a provider cache.
    return {CODEX_MARKER: marker_bytes, CODEX_MCP: mcp_bytes}


_CODEX_BEGIN = "# BEGIN LOCAL AI HUB MANAGED"
_CODEX_END = "# END LOCAL AI HUB MANAGED"
_CONFIG_LIMIT = 4 * 1024 * 1024


def _replace_exact_config(path: Path, before: bytes, after: bytes) -> None:
    """Replace only the exact current preimage, retaining unrelated raw bytes."""
    if _bounded_regular(path, _CONFIG_LIMIT) != before:
        raise ValueError("Codex configuration changed during route migration")
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.hub-route-", suffix=".tmp", dir=path.parent)
    try:
        try:
            if os.name != "nt":
                os.fchmod(descriptor, stat.S_IMODE(path.stat().st_mode))
            with os.fdopen(descriptor, "wb") as stream:
                descriptor = -1
                stream.write(after)
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            if descriptor != -1:
                os.close(descriptor)
        if _bounded_regular(path, _CONFIG_LIMIT) != before:
            raise ValueError("Codex configuration changed during route migration")
        replace_with_windows_retry(Path(temporary), path)
        if _bounded_regular(path, _CONFIG_LIMIT) != after:
            raise ValueError("Codex configuration changed after route migration")
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def retire_owned_codex_standalone(
    install_dir: Path, config_path: Path, *, backup_file: Callable[[Path], None] | None = None,
) -> tuple[bool, str]:
    """One-time cutover after the selected plugin cache has verified.

    Never retire an unowned, adopted, edited or ambiguously parsed standalone
    route. Only the exact setup-created local-ai table and its env subsection
    are removed; Serena, custom MCPs and other TOML are preserved byte-wise.
    Caller must have verified the selected plugin cache before invoking.
    """
    path = Path(config_path).absolute()
    owner_marker = {"begin": _CODEX_BEGIN, "end": _CODEX_END}
    try:
        raw = _bounded_regular(path, _CONFIG_LIMIT)
        text = raw.decode("utf-8")
        data = tomllib.loads(text)
        plugins = data.get("plugins")
        selected = plugins.get("local-ai-hub@local-ai-hub") if isinstance(plugins, dict) else None
        if not isinstance(selected, dict) or selected.get("enabled") is not True:
            return False, "Codex Hub plugin selection changed; standalone route preserved"
        servers = data.get("mcp_servers")
        if not isinstance(servers, dict) or "local-ai" not in servers:
            return True, "No standalone Codex Hub MCP route remains"
        if text.count(_CODEX_BEGIN) != 1 or text.count(_CODEX_END) != 1:
            return False, "Standalone Codex Hub MCP route is not in one setup-owned block; review it manually"
        start = text.index(_CODEX_BEGIN)
        end = text.index(_CODEX_END) + len(_CODEX_END)
        if start >= end:
            return False, "Standalone Codex Hub MCP block is ambiguous; configuration preserved"
        block = text[start:end]
        parsed = tomllib.loads(block)
        managed = parsed.get("mcp_servers")
        if not isinstance(managed, dict) or managed.get("local-ai") != servers["local-ai"]:
            return False, "Standalone Codex Hub MCP route is outside its setup-owned block; configuration preserved"

        ownership = read_install_manifest(install_dir)
        records = [record for record in ownership["external_ownership"]
                   if record["kind"] == "text_block" and record["path"] == str(path)
                   and record["owner_marker"] == owner_marker]
        if len(records) != 1 or records[0].get("created_by_hub") is not True:
            return False, "Standalone Codex Hub MCP route was not created by this installation; configuration preserved"
        prior = block.replace("\r\n", "\n")
        assert_external_block_writable(install_dir, path, owner_marker=owner_marker, current_block=prior)

        kept: list[str] = []
        dropping = False
        found = 0
        for line in block.splitlines(keepends=True):
            clean = line.rstrip("\r\n")
            if clean == _CODEX_END:
                dropping = False
            elif clean.startswith("[") and clean.endswith("]"):
                if clean == "[mcp_servers.local-ai]":
                    found += 1
                dropping = clean in {"[mcp_servers.local-ai]", "[mcp_servers.local-ai.env]"}
                if clean.startswith("[mcp_servers.local-ai.") and not dropping:
                    return False, "Unknown standalone Codex Hub MCP subsection; configuration preserved"
            if not dropping:
                kept.append(line)
        if found != 1:
            return False, "Standalone Codex Hub MCP table is not in the exact setup format; configuration preserved"
        replacement = "".join(kept)
        updated = (text[:start] + replacement + text[end:]).encode("utf-8")
        expected = copy.deepcopy(data)
        del expected["mcp_servers"]["local-ai"]
        actual = tomllib.loads(updated.decode("utf-8"))
        if not expected["mcp_servers"] and "mcp_servers" not in actual:
            del expected["mcp_servers"]
        if actual != expected:
            return False, "Removing the standalone Codex MCP route would change other configuration; preserved"
        if backup_file is not None:
            backup_file(path)
        # Recheck the same owned block and full original file before writing.
        assert_external_block_writable(install_dir, path, owner_marker=owner_marker, current_block=prior)
        _replace_exact_config(path, raw, updated)
        postimage = replacement.replace("\r\n", "\n")
        try:
            record_external_block(
                install_dir, path, kind="text_block", owner_marker=owner_marker,
                preimage=prior, postimage=postimage,
            )
        except (OSError, ValueError) as error:
            # If ownership publication actually completed, verify that instead
            # of reversing a successful migration. Otherwise revert only when
            # both the old ledger and our exact afterimage still own the write.
            try:
                assert_external_block_writable(install_dir, path, owner_marker=owner_marker, current_block=postimage)
                if _bounded_regular(path, _CONFIG_LIMIT) == updated:
                    return True, "Retired standalone Codex Hub MCP route; ownership readback verified"
            except (OSError, ValueError):
                pass
            try:
                assert_external_block_writable(install_dir, path, owner_marker=owner_marker, current_block=prior)
                _replace_exact_config(path, updated, raw)
                return False, f"Codex route migration rolled back after ownership error: {type(error).__name__}"
            except (OSError, ValueError):
                return False, "Codex route migration ownership could not be reconciled; review the preserved configuration"
        if _bounded_regular(path, _CONFIG_LIMIT) != updated:
            return False, "Codex configuration changed during ownership publication; review it before activation"
        return True, "Retired unchanged setup-owned standalone Codex Hub MCP route; selected plugin remains enabled"
    except (OSError, UnicodeError, ValueError, tomllib.TOMLDecodeError) as error:
        return False, f"Standalone Codex Hub MCP route could not be safely retired: {type(error).__name__}"


def incoming_codex_portable_preimages(install_dir: Path, verified_portable_root: Path) -> dict[str, bytes]:
    """Recognize the exact two shipped files just swapped into an installation.

    The caller already verified the distinct release source. This is not an
    ownership adoption for a locally changed route and never reads a cache.
    """
    target = Path(install_dir).absolute()
    source = Path(verified_portable_root).absolute()
    if target.resolve() == source.resolve():
        return {}
    assets: dict[str, bytes] = {}
    for name in (CODEX_MCP, CODEX_MARKER):
        if not (source / name).is_file() or not (target / name).is_file():
            return {}
        shipped = _bounded_regular(source / name, 1024 * 1024)
        current = _bounded_regular(target / name, 1024 * 1024)
        if current != shipped:
            return {}
        assets[name] = current
    return assets


def previous_codex_transport_bytes(
    install_dir: Path, legacy_preimages: dict[str, bytes] | None = None,
) -> bytes | None:
    """Capture a verified installed transport before a release swaps its source."""
    root = Path(install_dir).absolute()
    legacy = (legacy_codex_transport_preimages(root) if legacy_preimages is None else legacy_preimages)
    if legacy:
        return legacy[CODEX_MCP]
    if not (root / GLOBAL_MARKER).is_file():
        return None
    manifest = json.loads(_bounded_regular(root / GLOBAL_MARKER, 4 * 1024 * 1024))
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, dict) or CODEX_MCP not in files:
        return None
    identity = {key: manifest.get(key) for key in ("generator_contract", "capability_generation", "files")}
    expected_id = _digest((json.dumps(identity, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    if (type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1
            or manifest.get("generation_id") != expected_id or CODEX_MARKER not in files):
        raise ValueError("Invalid owned Codex generation; previous transport cannot be verified")
    current = _bounded_regular(root / CODEX_MCP, 1024 * 1024)
    marker_bytes = _bounded_regular(root / CODEX_MARKER, 1024 * 1024)
    if _digest(current) != files[CODEX_MCP] or _digest(marker_bytes) != files[CODEX_MARKER]:
        raise ValueError("Owned Codex transport or marker changed before update")
    marker, detail = verified_plugin_generation(root / CODEX_PLUGIN)
    if (marker is None or marker["capability_generation"] != manifest["capability_generation"]
            or marker["files"].get("mcp.json") != files[CODEX_MCP]):
        raise ValueError(f"Owned Codex transport could not be verified: {detail}")
    return current


def _unique_json(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("ambiguous provider JSON configuration")
        result[key] = value
    return result


def retire_owned_json_key(
    install_dir: Path, config_path: Path, *, container: str, key: str,
    backup_file: Callable[[Path], None] | None = None,
) -> tuple[bool, str]:
    """Retire only an unchanged prior setup-created external JSON key."""
    path = Path(config_path).absolute()
    owner_marker = {"container": container, "key": key}
    if not path.exists() and not path.is_symlink():
        return True, "No Hub JSON key remains"
    try:
        raw = _bounded_regular(path, _CONFIG_LIMIT)
        data = json.loads(raw, object_pairs_hook=_unique_json)
        if not isinstance(data, dict):
            return False, "Standalone Hub MCP JSON configuration is not an object; preserved"
        parent = data
        for segment in container.split(".") if container else ():
            if not isinstance(parent, dict) or segment not in parent:
                return True, "No owned Hub JSON key remains"
            parent = parent[segment]
        if not isinstance(parent, dict):
            return False, "Hub JSON key container is not an object; preserved"
        if key not in parent:
            return True, "No owned Hub JSON key remains"
        value = parent[key]
        ownership = read_install_manifest(install_dir)
        records = [record for record in ownership["external_ownership"]
                   if record["kind"] == "json_key" and record["path"] == str(path)
                   and record["owner_marker"] == owner_marker]
        if len(records) != 1 or records[0].get("created_by_hub") is not True:
            return False, "Hub JSON key was not created by this installation; preserved"
        assert_external_json_key_writable(
            install_dir, path, container=container, key=key, current_value=value,
        )
        del parent[key]
        updated = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if backup_file is not None:
            backup_file(path)
        assert_external_json_key_writable(
            install_dir, path, container=container, key=key, current_value=value,
        )
        _replace_exact_config(path, raw, updated)
        try:
            forget_external_record(install_dir, path, kind="json_key", owner_marker=owner_marker)
        except (OSError, ValueError, RuntimeError) as error:
            try:
                ownership = read_install_manifest(install_dir)
                remains = any(record["kind"] == "json_key" and record["path"] == str(path)
                              and record["owner_marker"] == owner_marker for record in ownership["external_ownership"])
                if not remains and _bounded_regular(path, _CONFIG_LIMIT) == updated:
                    return True, "Retired Hub JSON key; ownership readback verified"
                assert_external_json_key_writable(
                    install_dir, path, container=container, key=key, current_value=value,
                )
                _replace_exact_config(path, updated, raw)
                return False, f"Hub JSON key migration rolled back after ownership error: {type(error).__name__}"
            except (OSError, ValueError):
                return False, "Hub JSON key migration ownership could not be reconciled; configuration preserved"
        if _bounded_regular(path, _CONFIG_LIMIT) != updated:
            return False, "Hub MCP JSON configuration changed during ownership publication"
        return True, "Retired unchanged setup-owned Hub JSON key"
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        return False, f"Hub JSON key could not be safely retired: {type(error).__name__}"


def retire_owned_json_standalone(
    install_dir: Path, config_path: Path, *, backup_file: Callable[[Path], None] | None = None,
) -> tuple[bool, str]:
    """Retire only a prior setup-created standalone local-ai MCP key."""
    return retire_owned_json_key(
        install_dir, config_path, container="mcpServers", key="local-ai", backup_file=backup_file,
    )


def refresh_owned_instruction_block(
    install_dir: Path, target: Path, *, begin: str, end: str, replacement: str,
    backup_file: Callable[[Path], None] | None = None,
    max_document_chars: int | None = None,
) -> tuple[bool, str]:
    """Refresh a single existing owned instruction block, preserving outside bytes."""
    path = Path(target).absolute()
    owner_marker = {"begin": begin, "end": end}
    try:
        raw = _bounded_regular(path, _CONFIG_LIMIT)
        text = raw.decode("utf-8")
        if (text.count(begin) != 1 or text.count(end) != 1
                or text.index(begin) >= text.index(end)
                or replacement.count(begin) != 1 or replacement.count(end) != 1
                or not replacement.startswith(begin) or not replacement.endswith(end)):
            return False, "Instruction block is absent or ambiguous; preserved"
        start = text.index(begin)
        stop = text.index(end) + len(end)
        old = text[start:stop]
        prior = old
        try:
            assert_external_block_writable(install_dir, path, owner_marker=owner_marker, current_block=prior)
        except ValueError:
            prior = old.replace("\r\n", "\n")
            if prior == old:
                raise
            assert_external_block_writable(install_dir, path, owner_marker=owner_marker, current_block=prior)
        # Match the existing newline style without rewriting any other block.
        post = replacement.replace("\r\n", "\n")
        if "\r\n" in old and "\n" not in old.replace("\r\n", ""):
            post = post.replace("\n", "\r\n")
        updated_text = text[:start] + post + text[stop:]
        if max_document_chars is not None and len(updated_text) > max_document_chars:
            return False, "Refreshed instruction block would exceed the host document limit; preserved"
        updated = updated_text.encode("utf-8")
        if updated == raw:
            return True, "Owned instruction block already matches current generation"
        if backup_file is not None:
            backup_file(path)
        assert_external_block_writable(install_dir, path, owner_marker=owner_marker, current_block=prior)
        _replace_exact_config(path, raw, updated)
        try:
            record_external_block(
                install_dir, path, kind="text_block", owner_marker=owner_marker,
                preimage=prior, postimage=post,
            )
        except (OSError, ValueError, RuntimeError) as error:
            try:
                assert_external_block_writable(install_dir, path, owner_marker=owner_marker, current_block=post)
                if _bounded_regular(path, _CONFIG_LIMIT) == updated:
                    return True, "Owned instruction refresh readback verified"
            except (OSError, ValueError):
                pass
            try:
                assert_external_block_writable(install_dir, path, owner_marker=owner_marker, current_block=prior)
                _replace_exact_config(path, updated, raw)
                return False, f"Instruction refresh rolled back after ownership error: {type(error).__name__}"
            except (OSError, ValueError):
                return False, "Instruction refresh ownership could not be reconciled; preserved current file"
        if _bounded_regular(path, _CONFIG_LIMIT) != updated:
            return False, "Instruction file changed during ownership publication"
        return True, "Refreshed exact owned instruction block"
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        return False, f"Instruction block could not be safely refreshed: {type(error).__name__}"


def read_provider_update_report(install_dir: Path) -> dict | None:
    """Read the exact prior installation's persisted component choices only."""
    root = Path(install_dir).absolute()
    path = root / "setup-report.json"
    if not path.exists() and not path.is_symlink():
        return None
    report = json.loads(_bounded_regular(path, 8 * 1024 * 1024), object_pairs_hook=_unique_json)
    if (not isinstance(report, dict) or type(report.get("schema_version")) is not int
            or report["schema_version"] != 1
            or report.get("status") not in {"completed", "completed_with_manual_steps"}
            or not isinstance(report.get("install_dir"), str)
            or os.path.normcase(os.path.abspath(report["install_dir"])) != os.path.normcase(str(root))
            or not isinstance(report.get("selected"), dict)):
        return None
    return report


def refresh_owned_json_mcp_entry(
    install_dir: Path, config_path: Path, *, container: str,
    make_entry: Callable[[object], dict],
    backup_file: Callable[[Path], None] | None = None,
    validate_document: Callable[[dict], bool] | None = None,
) -> tuple[bool, str]:
    """Update an existing exact-owned MCP entry, never create a new route."""
    path = Path(config_path).absolute()
    try:
        raw = _bounded_regular(path, _CONFIG_LIMIT)
        data = json.loads(raw, object_pairs_hook=_unique_json)
        current_container = data
        for segment in container.split("."):
            if not isinstance(current_container, dict) or not isinstance(current_container.get(segment), dict):
                return False, "MCP container is absent; configuration preserved"
            current_container = current_container[segment]
        if "local-ai" not in current_container:
            return False, "Existing standalone Hub MCP route is absent; no route installed"
        if validate_document is not None and not validate_document(data):
            return False, "Standalone Hub route is ambiguous; configuration preserved"
        prior = current_container["local-ai"]
        assert_external_json_key_writable(
            install_dir, path, container=container, key="local-ai", current_value=prior,
        )
        desired = make_entry(prior)
        if not isinstance(desired, dict) or not desired:
            return False, "Current Hub MCP route was not generated; configuration preserved"
        if desired == prior:
            return True, "Owned standalone Hub MCP entry already matches current generation"
        current_container["local-ai"] = desired
        updated = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if backup_file is not None:
            backup_file(path)
        assert_external_json_key_writable(
            install_dir, path, container=container, key="local-ai", current_value=prior,
        )
        _replace_exact_config(path, raw, updated)
        try:
            record_external_json_key(
                install_dir, path, container=container, key="local-ai",
                preimage=prior, postimage=desired,
            )
        except (OSError, ValueError, RuntimeError) as error:
            try:
                assert_external_json_key_writable(
                    install_dir, path, container=container, key="local-ai", current_value=desired,
                )
                if _bounded_regular(path, _CONFIG_LIMIT) == updated:
                    return True, "Owned standalone MCP refresh readback verified"
            except (OSError, ValueError):
                pass
            try:
                assert_external_json_key_writable(
                    install_dir, path, container=container, key="local-ai", current_value=prior,
                )
                _replace_exact_config(path, updated, raw)
                return False, f"Standalone MCP refresh rolled back after ownership error: {type(error).__name__}"
            except (OSError, ValueError):
                return False, "Standalone MCP refresh ownership could not be reconciled; configuration preserved"
        if _bounded_regular(path, _CONFIG_LIMIT) != updated:
            return False, "Standalone MCP configuration changed during ownership publication"
        return True, "Refreshed exact owned standalone Hub MCP entry"
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        return False, f"Standalone MCP entry could not be safely refreshed: {type(error).__name__}"


def verified_local_provider_origin(record_path: Path, expected_source: Path) -> bool:
    """Confirm a client receipt points at exactly this ordinary installed source."""
    raw = _bounded_regular(record_path, 1024 * 1024)
    receipt = json.loads(raw, object_pairs_hook=_unique_json)
    source = receipt.get("source") if isinstance(receipt, dict) else None
    if not isinstance(source, str) or not Path(source).is_absolute() or receipt.get("type") != "local":
        return False
    expected = os.path.normcase(os.path.abspath(os.fspath(expected_source)))
    actual = os.path.normcase(os.path.abspath(source))
    return actual == expected and not _has_link_component(expected_source)
