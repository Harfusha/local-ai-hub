"""Find contradictory skill rules and drift between equal-generation snapshots.

This is a read-only checker. It scans repository skills and provider bundles,
compares only provider copies tagged with the same capability generation, and
never edits generated or installed skill files.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
_OPTIONAL = re.compile(r"\b(?:optional(?:ly)?|may|might|not required|only when|when useful)\b", re.I)
_REQUIRED = re.compile(r"\b(?:required|mandatory|must|always|never skip)\b", re.I)
_MODAL = re.compile(r"\b(?:required|mandatory|must|optional|optionally|may|might|always|is|are|be|to)\b", re.I)
_BULLET = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)(.+?)\s*$")
_QUICK_START_FIELDS = ("Trigger", "Skip", "Example", "Expected", "On failure")


def _version_key(value: str) -> tuple[object, ...]:
    """Return SemVer precedence; invalid or missing versions sort first."""
    match = _VERSION.fullmatch(value.strip())
    if not match:
        return (0, 0, 0, 0, ())
    major, minor, patch, prerelease = match.groups()
    if prerelease is None:
        return (int(major), int(minor), int(patch), 1, ())
    parts = tuple((0, int(part)) if part.isdigit() else (1, part.lower())
                  for part in prerelease.split("."))
    return (int(major), int(minor), int(patch), 0, parts)


def _metadata(text: str) -> dict[str, str]:
    """Read small scalar fields from a skill's YAML front matter."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.match(r"^([A-Za-z0-9_-]+):\s*(.*?)\s*$", line)
        if match:
            fields[match.group(1).lower()] = match.group(2).strip("\"'")
    return fields


def select_highest_version(paths: list[Path]) -> Path:
    """Select latest SemVer, then explicit numeric priority, then stable path."""
    if not paths:
        raise ValueError("at least one skill path is required")

    def key(path: Path) -> tuple[object, ...]:
        metadata = _metadata(path.read_text(encoding="utf-8"))
        try:
            priority = int(metadata.get("priority", "0"))
        except ValueError:
            priority = 0
        return (_version_key(metadata.get("version", "")), priority, path.as_posix().casefold())

    return max(paths, key=key)


def _rule_strength(line: str) -> str | None:
    if _OPTIONAL.search(line):
        return "optional"
    if _REQUIRED.search(line):
        return "required"
    return None


def _rule_signature(line: str) -> str:
    match = _BULLET.match(line)
    body = match.group(1) if match else line
    body = _MODAL.sub(" ", body.lower())
    words = re.findall(r"[a-z0-9_]+", body)
    return " ".join(word for word in words if word not in {"call", "use", "do", "does"})


def inspect_skill_text(text: str, label: str) -> list[str]:
    """Report repeated bullets and same-subject required/optional conflicts."""
    findings: list[str] = []
    duplicates: dict[str, list[int]] = defaultdict(list)
    strengths: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))

    for number, line in enumerate(text.splitlines(), start=1):
        match = _BULLET.match(line)
        if not match:
            continue
        body = match.group(1)
        normalized = " ".join(re.findall(r"[a-z0-9_]+", body.lower()))
        if normalized:
            duplicates[normalized].append(number)
        strength = _rule_strength(body)
        signature = _rule_signature(body)
        if strength and signature:
            strengths[signature][strength].append(number)

    for lines in duplicates.values():
        if len(lines) > 1:
            findings.append(f"{label}:{lines[0]} repeated rule at lines {', '.join(map(str, lines[1:]))}")
    for signature, polarities in strengths.items():
        if "required" in polarities and "optional" in polarities:
            lines = sorted(polarities["required"] + polarities["optional"])
            findings.append(
                f"{label}:{lines[0]} required/optional conflict at lines {', '.join(map(str, lines[1:]))}: {signature}"
            )
    return findings


def _quick_start_findings(text: str, label: str) -> list[str]:
    """Require a compact, actionable quick start in every canonical skill copy."""
    heading = re.search(r"(?m)^## Quick start\s*$", text)
    if heading is None:
        return [f"{label}: missing Quick start section"]
    section = text[heading.end():]
    next_heading = re.search(r"(?m)^#{1,2}\s+", section)
    if next_heading is not None:
        section = section[:next_heading.start()]

    findings: list[str] = []
    for field in _QUICK_START_FIELDS:
        matches = re.findall(
            rf"(?im)^\s*[-*]\s*{re.escape(field)}:\s*(\S.*)$",
            section,
        )
        if len(matches) != 1:
            findings.append(f"{label}: Quick start needs exactly one {field} field")
        elif field == "Trigger" and len(matches[0]) > 120:
            findings.append(f"{label}: Quick start Trigger must be 120 characters or fewer")
    return findings


def _skill_paths(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.rglob("SKILL.md") if path.is_file())


def _version_findings(paths: list[Path], label: str) -> list[str]:
    by_name: dict[str, list[Path]] = defaultdict(list)
    for path in paths:
        metadata = _metadata(path.read_text(encoding="utf-8"))
        name = metadata.get("name", path.parent.name).casefold()
        by_name[name].append(path)

    findings: list[str] = []
    for name, candidates in by_name.items():
        if len(candidates) < 2:
            continue
        winner = select_highest_version(candidates)
        winner_meta = _metadata(winner.read_text(encoding="utf-8"))
        try:
            winner_priority = int(winner_meta.get("priority", "0"))
        except ValueError:
            winner_priority = 0
        winner_key = (_version_key(winner_meta.get("version", "")), winner_priority)
        peers = [path for path in candidates if path != winner and
                 (_version_key(_metadata(path.read_text(encoding="utf-8")).get("version", "")),
                  _numeric_priority(path)) == winner_key]
        if any(path.read_bytes() != winner.read_bytes() for path in peers):
            findings.append(f"{label}: ambiguous top version for skill '{name}': {winner.as_posix()}")
    return findings


def _numeric_priority(path: Path) -> int:
    try:
        return int(_metadata(path.read_text(encoding="utf-8")).get("priority", "0"))
    except ValueError:
        return 0


def _provider_snapshot_findings(root: Path) -> list[str]:
    grouped: dict[tuple[str, str], list[tuple[str, Path]]] = defaultdict(list)
    for bundle in sorted((root / "plugins").glob("*/local-ai-hub")):
        marker = bundle / "capability-generation.json"
        if not marker.is_file():
            continue
        try:
            data = json.loads(marker.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        generation = data.get("capability_generation") if isinstance(data, dict) else None
        contract = data.get("generator_contract") if isinstance(data, dict) else None
        if isinstance(generation, str) and generation:
            grouped[(generation, str(contract))].append((bundle.parent.name, bundle / "skills"))

    findings: list[str] = []
    for (generation, contract), providers in grouped.items():
        if len(providers) < 2:
            continue
        copies: dict[str, list[tuple[str, bytes]]] = defaultdict(list)
        for provider, skills_root in providers:
            for path in _skill_paths(skills_root):
                relative = path.relative_to(skills_root).as_posix()
                copies[relative].append((provider, path.read_bytes()))
        for relative, entries in copies.items():
            baseline = entries[0][1]
            drifted = [provider for provider, content in entries[1:] if content != baseline]
            missing_count = len(providers) - len(entries)
            if drifted or missing_count:
                providers_text = ", ".join([entries[0][0], *drifted])
                if missing_count:
                    providers_text += f"; missing from {missing_count} provider(s)"
                findings.append(
                    f"plugins skill drift for generation {generation} contract {contract}: {relative} differs in {providers_text}"
                )
    return findings


def check_skill_consistency(root: Path) -> list[str]:
    """Check skill quick starts, rule consistency, and provider snapshot drift."""
    findings: list[str] = []
    source_paths = _skill_paths(root / "skills")
    findings.extend(_version_findings(source_paths, "skills"))
    for path in source_paths:
        text = path.read_text(encoding="utf-8")
        label = path.relative_to(root).as_posix()
        findings.extend(inspect_skill_text(text, label))
        findings.extend(_quick_start_findings(text, label))

    for bundle in sorted((root / "plugins").glob("*/local-ai-hub")):
        skills_root = bundle / "skills"
        paths = _skill_paths(skills_root)
        findings.extend(_version_findings(paths, bundle.relative_to(root).as_posix()))
        for path in paths:
            text = path.read_text(encoding="utf-8")
            label = path.relative_to(root).as_posix()
            findings.extend(inspect_skill_text(text, label))
            findings.extend(_quick_start_findings(text, label))

    findings.extend(_provider_snapshot_findings(root))
    return sorted(set(findings))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="repository or isolated fixture root")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        findings = check_skill_consistency(root)
    except OSError as exc:
        print(f"skill consistency check failed: {exc}", file=sys.stderr)
        return 2
    if findings:
        print("\n".join(findings), file=sys.stderr)
        return 1
    print("No quick-start gaps, skill conflicts, duplicate rules, version ambiguities, or same-generation provider drift found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
