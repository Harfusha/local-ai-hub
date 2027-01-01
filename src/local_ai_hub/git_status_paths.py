"""Fail-closed parsing for Git porcelain-v1 NUL-delimited path records."""

import os
from pathlib import Path
from typing import Literal, TypedDict


PorcelainRename = TypedDict(
    "PorcelainRename", {"from": str, "to": str, "kind": Literal["rename", "copy"]},
)


class PorcelainStatus(TypedDict):
    branch: str
    modified: list[str]
    staged: list[str]
    untracked: list[str]
    conflicts: list[str]
    renames: list[PorcelainRename]


def status_root_prefix(root: str | Path) -> str:
    """Porcelain paths start at the worktree root even with a directory pathspec."""
    from .process_utils import hidden_run_kwargs, run_hidden

    if (Path(root) / ".git").exists():
        return ""
    result = run_hidden(
        ["git", "-C", str(root), "rev-parse", "--show-prefix"],
        capture_output=True, text=False, timeout=3.0, check=False,
        max_output_bytes=65536, **hidden_run_kwargs(),
    )
    if (result.returncode or getattr(result, "stdout_truncated", False)
            or not isinstance(result.stdout, bytes) or not result.stdout.endswith(b"/\n")):
        raise ValueError("could not identify Git status directory")
    return os.fsdecode(result.stdout[:-1])


def status_relative_path(path: str, prefix: str) -> str:
    """Keep the original filename, rejecting unexpected out-of-scope records."""
    if not path.startswith(prefix) or len(path) == len(prefix):
        raise ValueError("Git status path outside requested directory")
    return path[len(prefix):]


def parse_porcelain_status(output: bytes) -> PorcelainStatus | None:
    """Parse porcelain v1 with -z -b, preserving literal paths and renames."""
    if not isinstance(output, bytes) or not output.endswith(b"\0"):
        return None
    records = os.fsdecode(output).split("\0")[:-1]
    if not records or not records[0].startswith("## "):
        return None
    result: PorcelainStatus = {
        "branch": records[0][3:].split("...")[0].strip(),
        "modified": [], "staged": [], "untracked": [], "conflicts": [], "renames": [],
    }
    i = 1
    conflicts = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
    while i < len(records):
        record = records[i]
        i += 1
        if len(record) < 4 or record[2] != " ":
            return None
        code, path = record[:2], record[3:]
        if code == "??":
            result["untracked"].append(path)
            continue
        if any(c not in " MADRCUT" for c in code) or code == "  ":
            return None
        if code in conflicts:
            result["conflicts"].append(path)
        else:
            if code[0] in "MADRCT":
                result["staged"].append(path)
            if code[1] in "MDT":
                result["modified"].append(path)
        if "R" in code or "C" in code:
            if i >= len(records) or not records[i]:
                return None
            result["renames"].append({"from": records[i], "to": path, "kind": "rename" if "R" in code else "copy"})
            i += 1
    return result


def parse_porcelain_status_paths(output: bytes) -> list[str] | None:
    """Return changed paths, or ``None`` when Git returned malformed records."""
    if not isinstance(output, bytes) or (output and not output.endswith(b"\0")):
        return None

    records = os.fsdecode(output).split("\0")[:-1]
    paths: list[str] = []
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if len(record) < 4 or record[2] != " " or not record[3:]:
            return None
        paths.append(record[3:])
        if "R" in record[:2] or "C" in record[:2]:
            if index >= len(records) or not records[index]:
                return None
            paths.append(records[index])
            index += 1
    return paths
