"""Check or regenerate provider instruction snapshots without probing the host.

Use repository defaults verbatim, before hardware/profile resolution. Installed
instructions are generated separately from each installation's effective config.
This command does not launch the Hub, install plugins, or change user profiles.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.generator import (  # noqa: E402
    TOKEN_ECONOMIZER_SKILL_MD,
    CODEX_PLUGIN_MCP_ASSET,
    codex_portable_transport_bytes,
    provider_runtime_asset_hashes,
    generate_antigravity_skill_policy,
    generate_codex_plugin_policy,
    generate_skill_markdown,
    generate_skill_references,
    portable_provider_config,
)
from local_ai_hub.repo_plan.host_adapters import (  # noqa: E402
    MANAGED_PLANNER_INSTRUCTIONS,
    PLANNER_BLOCK_END,
    PLANNER_BLOCK_START,
)

PROVIDERS = ("antigravity", "claude", "codex", "copilot", "cursor", "devin", "gemini")
PROVIDER_GENERATOR_CONTRACT = 2


def portable_provider_skills(root: Path) -> dict[str, bytes]:
    """Render the shipped skill files from repository defaults and static sources."""
    cfg = portable_provider_config(root)
    orchestrator = generate_skill_markdown(cfg).rstrip() + "\n"
    references = generate_skill_references(cfg)
    shared = {
        "local-ai-orchestrator/SKILL.md": orchestrator.encode(),
        "local-ai-orchestrator/agents/openai.yaml": (
            root / "skills/local-ai-orchestrator/agents/openai.yaml"
        ).read_bytes(),
        "plan-led-work/SKILL.md": (root / "skills/plan-led-work/SKILL.md").read_bytes(),
        "token-economizer/SKILL.md": TOKEN_ECONOMIZER_SKILL_MD.encode(),
    }
    shared.update({
        f"local-ai-orchestrator/references/{name}": (content.rstrip() + "\n").encode()
        for name, content in references.items()
    })
    return shared


def expected_files(root: Path = ROOT) -> dict[Path, bytes]:
    """Return only tracked, portable documentation outputs, with stable newlines."""
    shared = portable_provider_skills(root)
    result = {root / "skills/token-economizer/SKILL.md": shared["token-economizer/SKILL.md"]}
    result[root / "plugins/antigravity/local-ai-hub/rules/AGENTS.md"] = (
        generate_antigravity_skill_policy().rstrip() + "\n"
    ).encode()
    result[root / "plugins/codex/local-ai-hub/AGENTS.md"] = generate_codex_plugin_policy().encode()
    result[root / CODEX_PLUGIN_MCP_ASSET] = codex_portable_transport_bytes()
    for provider in PROVIDERS:
        target = root / "plugins" / provider / "local-ai-hub" / "skills"
        result.update({target / name: content for name, content in shared.items()})
    guide = root / "AGENTS.md"
    contents = guide.read_text(encoding="utf-8")
    pattern = re.escape(PLANNER_BLOCK_START) + r".*?" + re.escape(PLANNER_BLOCK_END)
    updated, count = re.subn(pattern, lambda _: MANAGED_PLANNER_INSTRUCTIONS, contents, flags=re.S)
    if count != 1:
        raise ValueError("AGENTS.md must contain exactly one managed planner block")
    result[guide] = updated.encode()
    return result


def provider_capability_manifests(
    root: Path = ROOT,
    *,
    generated_files: dict[Path, bytes] | None = None,
    runtime_overrides: dict[Path, bytes] | None = None,
) -> dict[Path, bytes]:
    """Render cache markers binding provider assets to the current generated capability text."""
    if generated_files is None:
        generated_files = {}
    runtime_overrides = dict(runtime_overrides or {})
    shared = portable_provider_skills(root)
    generated: dict[str, dict[str, bytes]] = {}
    for provider in PROVIDERS:
        plugin_root = root / "plugins" / provider / "local-ai-hub"
        generated[provider] = {
            f"skills/{name}": generated_files.get(plugin_root / "skills" / name, content)
            for name, content in shared.items()
        }
    codex_transport = root / CODEX_PLUGIN_MCP_ASSET
    canonical_transport = codex_portable_transport_bytes()
    if generated_files.get(codex_transport, canonical_transport) != canonical_transport:
        raise ValueError("Portable provider markers require the canonical default HTTP transport")
    generated["codex"]["mcp.json"] = canonical_transport
    antigravity_policy = root / "plugins/antigravity/local-ai-hub/rules/AGENTS.md"
    generated["antigravity"]["rules/AGENTS.md"] = generated_files.get(
        antigravity_policy,
        (generate_antigravity_skill_policy().rstrip() + "\n").encode(),
    )
    for provider, entrypoint in (("codex", "AGENTS.md"), ("gemini", "GEMINI.md")):
        path = root / "plugins" / provider / "local-ai-hub" / entrypoint
        if path in generated_files:
            generated[provider][entrypoint] = generated_files[path]
        elif path.is_file():
            # Standalone callers bind rendered on-disk entrypoints; Gemini is never generated here.
            generated[provider][entrypoint] = path.read_text(encoding="utf-8").encode("utf-8")

    all_files = {
        f"{provider}/{name}": hashlib.sha256(content).hexdigest()
        for provider, files in generated.items()
        for name, content in sorted(files.items())
    }
    generation_payload = {
        "generator_contract": PROVIDER_GENERATOR_CONTRACT,
        "files": all_files,
    }
    generation_id = hashlib.sha256(
        json.dumps(generation_payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    result: dict[Path, bytes] = {}
    for provider, files in generated.items():
        file_hashes = provider_runtime_asset_hashes(
            root / "plugins" / provider / "local-ai-hub", provider,
            required=(root / "pyproject.toml").is_file(),
        )
        for name in file_hashes:
            path = root / "plugins" / provider / "local-ai-hub" / name
            if path in runtime_overrides:
                file_hashes[name] = hashlib.sha256(runtime_overrides.pop(path)).hexdigest()
        file_hashes.update({
            name: hashlib.sha256(content).hexdigest()
            for name, content in sorted(files.items())
        })
        payload = {
            "schema_version": 1,
            "capability_generation": generation_id,
            "generator_contract": PROVIDER_GENERATOR_CONTRACT,
            "files": file_hashes,
        }
        payload["content_id"] = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        marker = root / "plugins" / provider / "local-ai-hub" / "capability-generation.json"
        result[marker] = (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode()
    if runtime_overrides:
        raise ValueError("Portable marker override does not match a known runtime asset")
    return result


def _portable_codex_transport_path(root: Path) -> Path:
    """Do not let a source-snapshot refresh overwrite a selected live transport."""
    from local_ai_hub.generated_assets import _regular_target

    path = _regular_target(root, CODEX_PLUGIN_MCP_ASSET)
    if path.is_file() and json.loads(path.read_bytes()) != json.loads(codex_portable_transport_bytes()):
        raise ValueError("Portable provider sync cannot overwrite nonportable Codex transport")
    return path


def write_provider_capability_manifests(root: Path = ROOT) -> None:
    """Refresh portable markers only after their canonical transport is present."""
    path = _portable_codex_transport_path(root)
    content = codex_portable_transport_bytes()
    if not path.is_file() or path.read_bytes() != content:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    for path, content in provider_capability_manifests(root).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_bytes() != content:
            path.write_bytes(content)


def verify_provider_capability_cache(root: Path, provider: str) -> bool:
    """Require both the marker and every marked asset to match current generated output."""
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider: {provider}")
    marker = root / "plugins" / provider / "local-ai-hub" / "capability-generation.json"
    expected = provider_capability_manifests(root)[marker]
    if not marker.is_file() or marker.read_bytes() != expected:
        return False
    manifest = json.loads(expected)
    bundle = marker.parent
    for relative, digest in manifest["files"].items():
        path = bundle / relative
        if not path.is_file():
            return False
        content = (
            path.read_text(encoding="utf-8").encode("utf-8")
            if relative in {"AGENTS.md", "GEMINI.md"}
            else path.read_bytes()
        )
        if hashlib.sha256(content).hexdigest() != digest:
            return False
    return True


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Report drift without writing (default)")
    mode.add_argument("--write", action="store_true", help="Regenerate tracked documentation snapshots")
    args = parser.parse_args(argv)
    if args.write:
        _portable_codex_transport_path(root)
    outputs = expected_files(root)
    outputs.update(provider_capability_manifests(root, generated_files=outputs))
    stale = [path for path, content in outputs.items() if not path.is_file() or path.read_bytes() != content]
    stale.extend(
        root / "plugins" / provider / "local-ai-hub" / "capability-generation.json"
        for provider in PROVIDERS
        if not verify_provider_capability_cache(root, provider)
    )
    stale = list(dict.fromkeys(stale))
    for path in stale:
        print(f"{'updated' if args.write else 'stale'}: {path.relative_to(root).as_posix()}")
        if args.write:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(outputs[path])
    print(f"Provider documentation: {len(outputs)} files checked, {len(stale)} {'updated' if args.write else 'stale'}.")
    return 0 if args.write or not stale else 1


if __name__ == "__main__":
    raise SystemExit(main())
