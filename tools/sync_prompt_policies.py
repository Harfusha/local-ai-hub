"""Synchronize concise install/update reference blocks without loading setup/runtime.

The actual runtime policy is generated for the installed configuration. Operator
prompts link that policy and the canonical guides instead of copying its contents.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.generator import (  # noqa: E402
    GLOBAL_POLICY_BEGIN,
    OPERATOR_PROMPT_BEGIN,
    OPERATOR_PROMPT_END,
    TOKEN_ECONOMY_POLICY_BEGIN,
    generate_operator_prompt_guidance,
)

CANONICAL_PROMPT_PATHS = (
    ROOT / "docs/INSTALL_PROMPT.md",
    ROOT / "docs/UPDATE_PROMPT.md",
)
BLOCK_PATTERN = re.compile(re.escape(OPERATOR_PROMPT_BEGIN) + r".*?" + re.escape(OPERATOR_PROMPT_END), re.S)


def check_prompt_policies(paths: tuple[Path, ...] | None = None) -> tuple[bool, list[Path]]:
    """Check the shared reference block and reject duplicated full runtime policy."""
    expected = generate_operator_prompt_guidance()
    stale: list[Path] = []
    for path in CANONICAL_PROMPT_PATHS if paths is None else paths:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            stale.append(path)
            continue
        matches = list(BLOCK_PATTERN.finditer(text))
        if (len(matches) != 1 or matches[0].group() != expected
                or GLOBAL_POLICY_BEGIN in text or TOKEN_ECONOMY_POLICY_BEGIN in text):
            stale.append(path)
    return not stale, stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Check shared reference blocks without writing")
    mode.add_argument("--write", action="store_true", help="Refresh shared blocks (the default)")
    args = parser.parse_args(argv)
    if not args.check:
        expected = generate_operator_prompt_guidance()
        for path in CANONICAL_PROMPT_PATHS:
            text = path.read_text(encoding="utf-8")
            if len(BLOCK_PATTERN.findall(text)) != 1:
                print(f"refused: expected exactly one operator reference block in {path.relative_to(ROOT)}")
                return 1
            updated = BLOCK_PATTERN.sub(lambda _: expected, text)
            if updated != text:
                path.write_text(updated, encoding="utf-8")
    ok, stale = check_prompt_policies()
    for path in stale:
        print(f"stale: {path.relative_to(ROOT)}")
    if ok:
        print("Canonical operator reference blocks match generated source; no embedded runtime-policy copies.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
