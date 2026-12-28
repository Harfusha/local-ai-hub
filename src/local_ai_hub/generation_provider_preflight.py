"""Read-only installed provider closure proof for a future strict refresh."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat
from typing import Any

from .generated_assets import (
    GENERATOR_CONTRACT_VERSION,
    GenerationRefreshError,
    _REFRESH_TOTAL_LIMIT,
    _refresh_bytes,
    _refresh_digest,
    _refresh_snapshot,
    _refresh_target,
)
from .json_utils import dumps as json_dumps


def _object(raw: bytes, code: str) -> dict[str, Any]:
    def unique_fields(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise GenerationRefreshError(code)
            value[key] = item
        return value

    def reject_constant(_value):
        raise GenerationRefreshError(code)

    try:
        value = json.loads(raw, object_pairs_hook=unique_fields, parse_constant=reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise GenerationRefreshError(code) from None
    if not isinstance(value, dict):
        raise GenerationRefreshError(code)
    return value


def preflight_installed_provider_generation(
    root: Path, *, expected_install_id: str, expected_generation_id: str,
) -> dict[str, Any]:
    """Prove the exact prior installed provider generation without rendering.

    The expected identity must come from an already trusted owner receipt, not
    be adopted from an arbitrary mutable manifest. A future caller must
    coordinate the outer installer/config locks and recheck this static closure
    at publication under the generation lock. This does not claim a provider
    reloaded or a model qualified; it authorizes no writes or installation.
    """
    # Reuse the canonical renderer roster. Importing it does not render or
    # discover any external provider configuration.
    from .generator import _PROVIDER_RUNTIME_ASSETS

    root = Path(root).absolute()
    try:
        manifest, before = _refresh_snapshot(root, expected_install_id, expected_generation_id)
        capability_generation = manifest["capability_generation"]
        execution = before.get("generated/execution-capabilities.json")
        if (not _refresh_digest(capability_generation) or execution is None
                or _object(execution, "generation_provider_profile_invalid").get("generation_id")
                != capability_generation):
            raise GenerationRefreshError("generation_provider_profile_invalid")

        files = manifest["files"]
        def mirrored_skill(name: str) -> bool:
            return (name.startswith("skills/local-ai-orchestrator/")
                    or name == "skills/token-economizer/SKILL.md")

        mirrored = {name: digest for name, digest in files.items() if mirrored_skill(name)}
        required_skills = {"skills/local-ai-orchestrator/SKILL.md", "skills/token-economizer/SKILL.md",
                           *(f"skills/local-ai-orchestrator/references/{name}"
                             for name in ("tools.md", "workflows.md", "multi-agent.md"))}
        if not required_skills <= mirrored.keys():
            raise GenerationRefreshError("generation_provider_profile_invalid")
        prefixes = {provider: f"plugins/{provider}/local-ai-hub/" for provider in _PROVIDER_RUNTIME_ASSETS}
        # Only the canonical renderer's known provider roots can be owned by
        # its installed generation. An unrelated unowned directory is ignored.
        if any(name.startswith("plugins/") and not any(name.startswith(prefix) for prefix in prefixes.values())
               for name in files):
            raise GenerationRefreshError("generation_provider_roster_changed")

        providers: dict[str, dict[str, Any]] = {}
        static_bytes = 0
        for provider, prefix in prefixes.items():
            marker_name = prefix + "capability-generation.json"
            owned = {name[len(prefix):]: digest for name, digest in files.items()
                     if name.startswith(prefix) and name != marker_name}
            directory = _refresh_target(root, prefix.rstrip("/"))
            try:
                info = directory.lstat()
            except FileNotFoundError:
                present = False
            else:
                if not stat.S_ISDIR(info.st_mode):
                    raise GenerationRefreshError("generation_provider_roster_changed")
                present = True
            if (present != (marker_name in before) or (owned and not present)):
                raise GenerationRefreshError("generation_provider_roster_changed")
            if not present:
                continue

            # Installed providers receive exact copies of the top-level
            # generated skills and references. Policy files are optional
            # only when absent; a newly present unowned policy is not proof.
            policies = {"AGENTS.md", "CLAUDE.md", "GEMINI.md", "rules/AGENTS.md"}
            allowed = mirrored.keys() | policies | ({"mcp.json"} if provider == "codex" else set())
            if ({name: digest for name, digest in owned.items() if mirrored_skill(name)} != mirrored
                    or not owned.keys() <= allowed
                    or (provider == "codex" and "mcp.json" not in owned)):
                raise GenerationRefreshError("generation_provider_marker_invalid")
            for name in policies - owned.keys():
                target = _refresh_target(root, prefix + name)
                try:
                    target.lstat()
                except FileNotFoundError:
                    pass
                else:
                    raise GenerationRefreshError("generation_provider_unowned_target")

            marker = _object(before[marker_name], "generation_provider_marker_invalid")
            member_digests = marker.get("files")
            marker_basis = {key: marker.get(key) for key in
                            ("schema_version", "capability_generation", "generator_contract", "files")}
            static_names = set(_PROVIDER_RUNTIME_ASSETS[provider])
            if (set(marker) != {*marker_basis, "content_id"}
                    or type(marker["schema_version"]) is not int or marker["schema_version"] != 1
                    or type(marker["generator_contract"]) is not int
                    or marker["generator_contract"] != GENERATOR_CONTRACT_VERSION
                    or marker["capability_generation"] != capability_generation
                    or not isinstance(member_digests, dict)
                    or static_names & owned.keys()
                    or set(member_digests) != static_names | owned.keys()
                    or not all(_refresh_digest(digest) for digest in member_digests.values())
                    or any(member_digests[name] != digest for name, digest in owned.items())
                    or marker["content_id"] != hashlib.sha256(
                        json_dumps(marker_basis, sort_keys=True).encode("utf-8")).hexdigest()):
                raise GenerationRefreshError("generation_provider_marker_invalid")

            static_hashes = {}
            for name in sorted(static_names):
                content = _refresh_bytes(root, prefix + name)
                if content is None or hashlib.sha256(content).hexdigest() != member_digests[name]:
                    raise GenerationRefreshError("generation_provider_static_changed")
                static_bytes += len(content)
                if static_bytes > _REFRESH_TOTAL_LIMIT:
                    raise GenerationRefreshError("generation_provider_size_limit")
                static_hashes[name] = member_digests[name]
            providers[provider] = {"content_id": marker["content_id"], "static_hashes": static_hashes}
    except OSError:
        raise GenerationRefreshError("generation_provider_unreadable") from None

    return {"status": "owned_provider_generation_verified",
            "generation_id": expected_generation_id, "capability_generation": capability_generation,
            "providers": providers,
            **({"refresh_receipt": manifest["refresh_receipt"]} if "refresh_receipt" in manifest else {})}
