"""InstructionEngine — atomic multi-file instruction management for AI clients."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from .base import InstructionTarget
from .registry import ClientRegistry


def _instruction_block(instructions: str, start: str, end: str) -> str:
    """Own the whole adapter payload, including text outside its planner tags."""
    text = instructions.replace("\r\n", "\n").replace("\r", "\n").strip()
    if start in text or end in text:
        if text.count(start) != 1 or text.count(end) != 1 or text.index(start) >= text.index(end):
            raise ValueError("adapter instruction markers are malformed")
        text = text.replace(start, "", 1).replace(end, "", 1).strip()
    if not text:
        raise ValueError("adapter instructions are empty")
    return f"{start}\n{text}\n{end}"


def _update_instruction_text(content: str, block: str | None, start: str, end: str) -> str:
    """Replace only complete standalone owned blocks; preserve every outside byte."""
    pattern = re.compile(
        rf"^{re.escape(start)}(?=\r?$).*?^{re.escape(end)}(?=\r?$)",
        re.MULTILINE | re.DOTALL,
    )
    matches = list(pattern.finditer(content))
    if len(matches) != content.count(start) or len(matches) != content.count(end):
        raise ValueError("existing instruction markers are malformed")

    def with_eol(payload: str, previous: str) -> str:
        # Keep the existing owned block's first line ending, or use the
        # surrounding file's first line ending for a newly appended block.
        first = re.search(r"\r\n|\n", previous)
        eol = first.group() if first else "\n"
        return payload.replace("\n", eol)

    if matches:
        # Only the first block receives the new payload. Other complete
        # managed duplicates can be removed, never unmarked legacy text.
        first = True

        def replace(match: re.Match[str]) -> str:
            nonlocal first
            if first and block is not None:
                first = False
                return with_eol(block, match.group())
            return ""

        return pattern.sub(replace, content)
    if block is None:
        return content

    prefix = content
    if prefix and not prefix.endswith("\n"):
        prefix += with_eol("\n", prefix)
    # No trailing separator outside the marker: a file that already ended in
    # a line break round-trips exactly after removal.
    return prefix + with_eol(block, prefix)


class InstructionEngine:
    """Manages transactional injection and removal of Hub instructions in client configuration files."""

    def __init__(self, client_id: str | None = None, repo_root: str | Path | None = None):
        self.adapter = ClientRegistry.get(client_id)
        self.repo_root = Path(repo_root).resolve() if repo_root else None

    def target_paths(self) -> list[tuple[InstructionTarget, Path]]:
        """Return list of (target, absolute_path) pairs for the active adapter."""
        if not self.repo_root:
            return []
        results = []
        for target in self.adapter.capabilities.instruction_targets:
            if target in {InstructionTarget.SYSTEM_PROMPT, InstructionTarget.NONE}:
                continue
            results.append((target, self.repo_root / target.value))
        return results

    def inject(self, *, dry_run: bool = False) -> dict[str, Any]:
        """Inject or update managed instructions in all supported client configuration files."""
        from local_ai_hub.repo_plan.host_adapters import PLANNER_BLOCK_START, PLANNER_BLOCK_END

        results: dict[str, Any] = {}
        for target, path in self.target_paths():
            try:
                block = _instruction_block(
                    self.adapter.get_instructions(target), PLANNER_BLOCK_START, PLANNER_BLOCK_END,
                )
                existing = path.read_bytes().decode("utf-8") if path.exists() else ""
                updated = _update_instruction_text(existing, block, PLANNER_BLOCK_START, PLANNER_BLOCK_END)
                changed = updated != existing
                if not dry_run and changed:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(updated.encode("utf-8"))
                results[str(path)] = {"success": True, "changed": changed, "dry_run": dry_run}
            except (OSError, ValueError) as exc:
                results[str(path)] = {"success": False, "error": str(exc), "dry_run": dry_run}
        return results

    def remove(self, *, dry_run: bool = False) -> dict[str, Any]:
        """Remove managed instructions from all target files, preserving user content."""
        from local_ai_hub.repo_plan.host_adapters import PLANNER_BLOCK_START, PLANNER_BLOCK_END

        results: dict[str, Any] = {}
        for target, path in self.target_paths():
            if not path.exists():
                continue
            try:
                existing = path.read_bytes().decode("utf-8")
                updated = _update_instruction_text(existing, None, PLANNER_BLOCK_START, PLANNER_BLOCK_END)
                changed = updated != existing
                if not dry_run and changed:
                    path.write_bytes(updated.encode("utf-8"))
                results[str(path)] = {"success": True, "changed": changed, "dry_run": dry_run}
            except (OSError, ValueError) as exc:
                results[str(path)] = {"success": False, "error": str(exc), "dry_run": dry_run}
        return results
