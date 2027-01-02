"""Explicit, bounded inspection of an exact staged llama.cpp runtime.

The help command never loads a model. Advertised options establish CLI syntax
only. Device placement, precision values and quality still require a run.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import threading
from typing import Any

from . import managed_stock_smoke as native
from .selected_pack_installer import compose_portable_stock_pack, stock

_probe_lock = threading.Lock()


class RuntimeHelpUnavailable(ValueError):
    """The pinned runtime help could not be observed; no syntax was proved."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.observation: dict | None = None


def _isolated_options(executable: Path) -> frozenset[str]:
    """Run only the pinned help command with an isolated DLL search context."""
    system_root = os.environ.get("SystemRoot", "") if os.name == "nt" else ""
    system_dir = str(Path(system_root) / "System32") if system_root else os.defpath
    env = {"PATH": str(executable.parent) + os.pathsep + system_dir}
    if system_root:
        env.update(SystemRoot=system_root, WINDIR=system_root)
    try:
        result = subprocess.run(
            [str(executable), "--help"], cwd=executable.parent, env=env, shell=False,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=3, check=False, text=True, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeHelpUnavailable("recipe_runtime_probe_help_failed") from exc
    output = result.stdout or ""
    if result.returncode != 0 or len(output) > 1_000_000:
        raise RuntimeHelpUnavailable("recipe_runtime_probe_help_unverified")
    options = {"--" + name for name in re.findall(r"(?<![A-Za-z0-9])--([a-z0-9]+(?:-[a-z0-9]+)*)", output)}
    if "--spec-type" in options:
        for value in ("draft-dspark", "draft-mtp", "draft-dflash2"):
            if re.search(r"\b" + value + r"\b", output):
                options.add("spec-type:" + value)
    return frozenset(options)


def probe_staged_recipe_runtime(stage: Any, *, probe_authorized: bool) -> dict:
    """Verify the pinned runtime closure before requesting its help output."""
    if probe_authorized is not True:
        raise ValueError("recipe_runtime_probe_authorization_required")
    if not _probe_lock.acquire(blocking=False):
        raise ValueError("recipe_runtime_probe_busy")
    try:
        pack = compose_portable_stock_pack(stage.profile_id)
        if stage.manifest_sha256 != pack.manifest_sha256 or stage.capability_id != pack.capability_id:
            raise ValueError("recipe_runtime_probe_manifest_mismatch")
        profile = stock._profile(stage.profile_id)
        if str(profile["runtime"].get("accelerator", "")).casefold() == "vulkan":
            raise ValueError("recipe_runtime_probe_backend_unsupported")
        expected = {name: (size, sha) for name, size, sha in profile["runtime_files"]}
        if not expected or len(expected) != len(profile["runtime_files"]):
            raise ValueError("recipe_runtime_probe_roster_invalid")
        paths, observed = {}, {}
        for member in stage.members:
            path = Path(member.destination)
            if member.kind not in {"model", "runtime"}:
                raise ValueError("recipe_runtime_probe_member_invalid")
            key = member.kind + ":" + path.name
            if key in paths or not path.is_absolute():
                raise ValueError("recipe_runtime_probe_member_invalid")
            paths[key] = str(path)
            if member.kind != "runtime":
                continue
            if path.resolve(strict=True) != path or path.is_symlink() or path.name not in expected:
                raise ValueError("recipe_runtime_probe_path_invalid")
            size, sha = native._sha256_file(path)
            if (size, sha) != expected[path.name] or (size, sha) != (member.size_bytes, member.sha256):
                raise ValueError("recipe_runtime_probe_digest_mismatch")
            observed[path.name] = (path, sha)
        if set(observed) != set(expected):
            raise ValueError("recipe_runtime_probe_roster_mismatch")
        executable_sha = profile["runtime"]["executable_sha256"]
        engines = [path for path, sha in observed.values() if sha == executable_sha]
        if len(engines) != 1:
            raise ValueError("recipe_runtime_probe_executable_missing")
        executable = engines[0]
        if any(path.parent != executable.parent for path, _ in observed.values()):
            raise ValueError("recipe_runtime_probe_directory_mismatch")
        # Windows can load adjacent DLLs before system libraries. Reject
        # unpinned native binaries in the executable directory.
        entries = list(executable.parent.iterdir())
        if len(entries) > 512 or any(
            p.suffix.casefold() in {".dll", ".exe", ".so", ".dylib"} and p.name not in expected
            for p in entries
        ):
            raise ValueError("recipe_runtime_probe_unpinned_binary")
        roster = [{"filename": name, "size_bytes": size, "sha256": sha}
                  for name, (size, sha) in sorted(expected.items())]
        identity = {"schema": "hub-recipe-runtime-probe/1", "profile_id": stage.profile_id,
                    "manifest_sha256": pack.manifest_sha256, "runtime_executable_sha256": executable_sha,
                    "runtime_roster_sha256": hashlib.sha256(json.dumps(
                        roster, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                    "model_loaded": False, "device_placement_verified": False,
                    "precision_values_verified": False, "execution_authorized": False}
        try:
            options = _isolated_options(executable)
        except RuntimeHelpUnavailable as exc:
            # Only an exact, already verified closure may contribute a failed
            # advisory observation. Standalone probes still fail explicitly.
            exc.observation = {**identity, "runtime_probe_status": "unavailable",
                               "advertised_options": [], "command_template": None,
                               "command_error": str(exc)}
            raise
        if type(options) is not frozenset:
            raise ValueError("recipe_runtime_probe_options_invalid")
        model_id = profile["model"] + "@sha256:" + profile["artifacts"][0]["sha256"]
        argv, command_error = None, None
        try:
            invocation = native.SelectedStockLlamaServerCommandFactory(lambda _: options)(
                profile, paths, executable, 1, model_id,
            )
            argv = list(invocation.argv)
            argv[argv.index("--port") + 1] = "<allocated-loopback-port>"
        except native.ManagedStockSmokeError as exc:
            command_error = str(exc)
        return {**identity, "advertised_options": sorted(options), "command_template": argv,
                "command_error": command_error}
    finally:
        _probe_lock.release()
