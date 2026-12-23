from __future__ import annotations

import json
from pathlib import Path

from tools.check_skill_consistency import (
    check_skill_consistency,
    inspect_skill_text,
    select_highest_version,
)

_FIXTURE_QUICK_START = "\n".join((
    "## Quick start",
    "- Trigger: Run the example task.",
    "- Skip: No matching request.",
    "- Example: Inspect one file.",
    "- Expected: A bounded result.",
    "- On failure: Report the blocker.",
))


def _skill(
    path: Path,
    *,
    name: str,
    version: str,
    body: str,
    priority: int = 0,
    quick_start: bool = True,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if quick_start:
        body = f"{_FIXTURE_QUICK_START}\n\n{body}"
    path.write_text(
        f"---\nname: {name}\nversion: {version}\npriority: {priority}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return path


def _provider(root: Path, name: str, generation: str, content: str) -> Path:
    bundle = root / "plugins" / name / "local-ai-hub"
    skills = bundle / "skills" / "example" / "SKILL.md"
    _skill(skills, name="example", version="1.0.0", body=content)
    (bundle / "capability-generation.json").write_text(
        json.dumps({"capability_generation": generation, "generator_contract": 2}),
        encoding="utf-8",
    )
    return skills


def test_reports_duplicate_rule_and_required_optional_conflict():
    text = "\n".join((
        "- `local_ai_task` is required for every analysis request.",
        "- `local_ai_task` is optional for every analysis request.",
        "- Preserve fresh repository evidence.",
        "- Preserve fresh repository evidence.",
    ))

    findings = inspect_skill_text(text, "fixture/SKILL.md")

    assert any("required/optional conflict" in finding for finding in findings)
    assert any("repeated rule" in finding for finding in findings)


def test_inspects_numbered_rules_for_conflicts_and_duplicates():
    text = "\n".join((
        "1. `task_checkpoint` is mandatory for every tracked change.",
        "2. `task_checkpoint` is optional for every tracked change.",
        "3. Preserve the active repository revision.",
        "4. Preserve the active repository revision.",
    ))

    findings = inspect_skill_text(text, "fixture/SKILL.md")

    assert any("required/optional conflict" in finding for finding in findings)
    assert any("repeated rule" in finding for finding in findings)


def test_semver_selects_numeric_latest_before_priority(tmp_path: Path):
    older = _skill(tmp_path / "v1.9" / "SKILL.md", name="example", version="1.9.0", body="old", priority=99)
    newer = _skill(tmp_path / "v1.10" / "SKILL.md", name="example", version="1.10.0", body="new", priority=0)
    same_version_low = _skill(tmp_path / "priority-2" / "SKILL.md", name="example", version="1.10.0", body="low", priority=2)
    same_version_high = _skill(tmp_path / "priority-10" / "SKILL.md", name="example", version="1.10.0", body="high", priority=10)

    assert select_highest_version([older, newer]) == newer
    assert select_highest_version([same_version_low, same_version_high]) == same_version_high


def test_same_generation_provider_copies_report_drift_only_within_group(tmp_path: Path):
    _provider(tmp_path, "codex", "portable-a", "- Keep rules stable.")
    claude = _provider(tmp_path, "claude", "portable-a", "- Keep rules stable.")
    _provider(tmp_path, "gemini", "portable-b", "- Profile-specific rules.")

    assert check_skill_consistency(tmp_path) == []

    claude.write_text("---\nname: example\nversion: 1.0.0\n---\n\n- Diverged rule.\n", encoding="utf-8")
    findings = check_skill_consistency(tmp_path)

    assert any("plugins skill drift" in finding and "example/SKILL.md" in finding for finding in findings)


def test_equal_version_content_tie_is_reported(tmp_path: Path):
    root = tmp_path / "skills"
    _skill(root / "example" / "one" / "SKILL.md", name="example", version="2.0.0", body="first")
    _skill(root / "example" / "two" / "SKILL.md", name="example", version="2.0.0", body="second")

    findings = check_skill_consistency(tmp_path)

    assert any("ambiguous top version" in finding for finding in findings)


def test_missing_quick_start_fields_are_reported(tmp_path: Path):
    skill = _skill(
        tmp_path / "skills" / "example" / "SKILL.md",
        name="example",
        version="1.0.0",
        quick_start=False,
        body="## Quick start\n- Trigger: Run the task.\n- Example: Read a file.",
    )

    findings = check_skill_consistency(tmp_path)

    assert any("Quick start needs exactly one Skip field" in finding for finding in findings)
    assert any("Quick start needs exactly one Expected field" in finding for finding in findings)
    assert any("Quick start needs exactly one On failure field" in finding for finding in findings)


def test_quick_start_trigger_must_be_short(tmp_path: Path):
    _skill(
        tmp_path / "skills" / "example" / "SKILL.md",
        name="example",
        version="1.0.0",
        quick_start=False,
        body="\n".join((
            "## Quick start",
            f"- Trigger: {'x' * 121}",
            "- Skip: No matching request.",
            "- Example: Inspect one file.",
            "- Expected: A bounded result.",
            "- On failure: Report the blocker.",
        )),
    )

    findings = check_skill_consistency(tmp_path)

    assert any("Trigger must be 120 characters or fewer" in finding for finding in findings)
