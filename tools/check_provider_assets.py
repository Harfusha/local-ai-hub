"""Check portable provider bundles and managed prompt blocks without side effects.

Regenerate stale assets with ``python tools/setup.py --config config.toml.example
--generate-only --skip-agent-config --skip-companion-skills``. This check uses
only source files and pure generators; it never starts Hub or configures a host.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.generator import (
    GLOBAL_POLICY_BEGIN,
    GLOBAL_POLICY_END,
    TOKEN_ECONOMY_POLICY_BEGIN,
    TOKEN_ECONOMY_POLICY_END,
    TOKEN_ECONOMIZER_SKILL_MD,
    generate_global_policy,
    generate_skill_markdown,
    generate_skill_references,
    generate_token_economy_policy,
)


PROVIDER_MANIFESTS = {
    "antigravity": "plugin.json",
    "claude": ".claude-plugin/plugin.json",
    "codex": "plugin.json",
    "copilot": "plugin.json",
    "cursor": ".cursor-plugin/plugin.json",
    "devin": "plugin.json",
    "gemini": "gemini-extension.json",
}


def expected_skills(root: Path) -> dict[str, str]:
    # Avoid hardware probing and installed-user overrides when generating
    # distributable instructions. The repository defaults are the sole input.
    config = tomllib.loads((root / "defaults.toml").read_text(encoding="utf-8"))
    expected = {
        "local-ai-orchestrator/SKILL.md": generate_skill_markdown(config).rstrip() + "\n",
        "token-economizer/SKILL.md": TOKEN_ECONOMIZER_SKILL_MD,
    }
    expected.update({
        f"local-ai-orchestrator/references/{name}": content.rstrip() + "\n"
        for name, content in generate_skill_references(config).items()
    })
    static_roots = (root / "skills" / "plan-led-work", root / "skills" / "local-ai-orchestrator" / "agents")
    for directory in static_roots:
        if not directory.is_dir():
            raise ValueError(f"Missing canonical provider skill assets: {directory}")
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                expected[path.relative_to(root / "skills").as_posix()] = path.read_text(encoding="utf-8")
    return expected


def violations(root: Path = ROOT) -> list[str]:
    expected = expected_skills(root)
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    problems: list[str] = []
    for provider, manifest_name in PROVIDER_MANIFESTS.items():
        bundle = root / "plugins" / provider / "local-ai-hub"
        manifest_path = bundle / manifest_name
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        if not isinstance(manifest, dict) or manifest.get("name") != "local-ai-hub" or manifest.get("version") != version:
            problems.append(f"Provider release identity differs: {manifest_path.relative_to(root)}")
        for relative, content in expected.items():
            path = bundle / "skills" / relative
            if not path.is_file() or path.read_text(encoding="utf-8") != content:
                problems.append(f"Stale provider skill: {path.relative_to(root)}")
        for skill in ("local-ai-orchestrator", "plan-led-work", "token-economizer"):
            for path in (bundle / "skills" / skill).rglob("*"):
                if path.is_file() and path.relative_to(bundle / "skills").as_posix() not in expected:
                    problems.append(f"Unexpected provider skill file: {path.relative_to(root)}")

    token_skill = root / "skills" / "token-economizer" / "SKILL.md"
    if token_skill.read_text(encoding="utf-8") != TOKEN_ECONOMIZER_SKILL_MD:
        problems.append(f"Stale canonical skill: {token_skill.relative_to(root)}")
    policies = (
        (GLOBAL_POLICY_BEGIN, GLOBAL_POLICY_END, generate_global_policy({})),
        (TOKEN_ECONOMY_POLICY_BEGIN, TOKEN_ECONOMY_POLICY_END, generate_token_economy_policy({})),
    )
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        path = root / "docs" / name
        text = path.read_text(encoding="utf-8")
        for begin, end, policy in policies:
            matches = re.findall(re.escape(begin) + r".*?" + re.escape(end), text, flags=re.DOTALL)
            if matches != [policy]:
                problems.append(f"Stale or ambiguous generated policy: {path.relative_to(root)} ({begin})")
    return sorted(problems)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        problems = violations(args.root.resolve())
    except (OSError, ValueError, KeyError) as exc:
        problems = [str(exc)]
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print("All seven provider bundles and canonical prompt policies match their offline generators.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
