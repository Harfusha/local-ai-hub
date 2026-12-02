"""Capture and remove only unchanged CI-generated provider assets."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess


INSTRUCTION_PATHS = (
    "plugins/antigravity/local-ai-hub/rules/AGENTS.md",
    "plugins/codex/local-ai-hub/AGENTS.md",
    "plugins/gemini/local-ai-hub/GEMINI.md",
)


def snapshot(root: Path) -> dict[str, str]:
    generated = root / "generated"
    if generated.is_symlink() or not generated.is_dir():
        raise ValueError("generated directory is missing or linked")
    result: dict[str, str] = {}
    for path in sorted(generated.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"linked generated path: {path}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"unexpected generated path: {path}")
        relative = path.relative_to(generated).as_posix()
        if relative == ".gitkeep":
            continue
        result[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not result:
        raise ValueError("provider generation produced no assets")
    return result


def capture(root: Path) -> dict[str, dict[str, object]]:
    instructions: dict[str, dict[str, object]] = {}
    for relative in INSTRUCTION_PATHS:
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"provider instruction is missing or linked: {relative}")
        generated = path.read_bytes()
        original = subprocess.run(
            ["git", "show", f"HEAD:{relative}"], cwd=root,
            check=True, capture_output=True,
        ).stdout
        instructions[relative] = {
            "generated_sha256": hashlib.sha256(generated).hexdigest(),
            "original_base64": base64.b64encode(original).decode("ascii"),
        }
    return {"generated": snapshot(root), "instructions": instructions}


def cleanup(root: Path, expected: dict[str, dict[str, object]]) -> None:
    current = snapshot(root)
    expected_generated = expected["generated"]
    if current != expected_generated:
        changed = sorted(name for name in set(current) | set(expected_generated)
                         if current.get(name) != expected_generated.get(name))
        raise ValueError(f"generated provider assets changed during tests: {changed}")
    instructions = expected["instructions"]
    for relative in INSTRUCTION_PATHS:
        entry = instructions.get(relative)
        path = root / relative
        if (not isinstance(entry, dict) or path.is_symlink() or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest()
                != entry.get("generated_sha256")):
            raise ValueError(f"provider instruction changed during tests: {relative}")

    for relative in current:
        (root / "generated" / relative).unlink()
    for relative in INSTRUCTION_PATHS:
        original = base64.b64decode(instructions[relative]["original_base64"], validate=True)
        (root / relative).write_bytes(original)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("capture", "cleanup"))
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.action == "capture":
        args.manifest.write_text(json.dumps(capture(root), sort_keys=True), encoding="utf-8")
    else:
        cleanup(root, json.loads(args.manifest.read_text(encoding="utf-8")))


if __name__ == "__main__":
    main()
