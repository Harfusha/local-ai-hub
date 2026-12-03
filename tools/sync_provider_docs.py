"""Check or regenerate provider instruction snapshots without probing the host.

Use repository defaults verbatim, before hardware/profile resolution. Installed
instructions are generated separately from each installation's effective config.
This command does not launch the Hub, install plugins, or change user profiles.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.generator import (  # noqa: E402
    TOKEN_ECONOMIZER_SKILL_MD,
    generate_antigravity_skill_policy,
    generate_codex_plugin_policy,
    generate_skill_markdown,
    generate_skill_references,
)
from local_ai_hub.repo_plan.host_adapters import (  # noqa: E402
    MANAGED_PLANNER_INSTRUCTIONS,
    PLANNER_BLOCK_END,
    PLANNER_BLOCK_START,
)

PROVIDERS = ("antigravity", "claude", "codex", "copilot", "cursor", "devin", "gemini")


def portable_provider_skills(root: Path) -> dict[str, bytes]:
    """Render the shipped skill files from repository defaults and static sources."""
    cfg = tomllib.loads((root / "defaults.toml").read_text(encoding="utf-8"))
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Report drift without writing (default)")
    mode.add_argument("--write", action="store_true", help="Regenerate tracked documentation snapshots")
    args = parser.parse_args(argv)
    outputs = expected_files()
    stale = [path for path, content in outputs.items() if not path.is_file() or path.read_bytes() != content]
    for path in stale:
        print(f"{'updated' if args.write else 'stale'}: {path.relative_to(ROOT).as_posix()}")
        if args.write:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(outputs[path])
    print(f"Provider documentation: {len(outputs)} files checked, {len(stale)} {'updated' if args.write else 'stale'}.")
    return 0 if args.write or not stale else 1


if __name__ == "__main__":
    raise SystemExit(main())
