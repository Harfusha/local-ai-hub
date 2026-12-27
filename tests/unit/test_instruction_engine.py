from __future__ import annotations

from pathlib import Path
import pytest

from local_ai_hub.client_adapters.instruction_engine import (
    InstructionEngine,
)

from local_ai_hub.client_adapters.registry import (
    get_adapter,
)


def test_instruction_engine_target_paths(tmp_path: Path):
    engine_ag = InstructionEngine("antigravity", repo_root=tmp_path)
    paths_ag = [p.name for _, p in engine_ag.target_paths()]
    assert "GEMINI.md" in paths_ag or "AGENTS.md" in paths_ag

    engine_claude = InstructionEngine("claude", repo_root=tmp_path)
    paths_claude = [p.name for _, p in engine_claude.target_paths()]
    assert "CLAUDE.md" in paths_claude

    engine_cursor = InstructionEngine("cursor", repo_root=tmp_path)
    paths_cursor = [p.name for _, p in engine_cursor.target_paths()]
    assert ".cursorrules" in paths_cursor


def test_instruction_engine_inject_and_remove(tmp_path: Path):
    engine = InstructionEngine("codex", repo_root=tmp_path)
    target_file = tmp_path / "AGENTS.md"
    target_file.write_text("# Existing User Guide\nDo not delete me.\n", encoding="utf-8")

    res_inject = engine.inject(dry_run=False)
    assert res_inject[str(target_file)]["success"] is True
    assert res_inject[str(target_file)]["changed"] is True

    content_after = target_file.read_text(encoding="utf-8")
    assert "# Existing User Guide" in content_after
    assert "LOCAL AI HUB" in content_after

    res_remove = engine.remove(dry_run=False)
    assert res_remove[str(target_file)]["success"] is True
    assert res_remove[str(target_file)]["changed"] is True

    content_final = target_file.read_text(encoding="utf-8")
    assert "# Existing User Guide" in content_final
    assert "LOCAL AI HUB" not in content_final


@pytest.mark.parametrize("client", ["codex", "claude", "cursor", "windsurf", "antigravity", "gemini_cli"])
def test_adapter_instruction_roundtrip_is_idempotent_and_preserves_user_bytes(tmp_path, client):
    from local_ai_hub.repo_plan.host_adapters import PLANNER_BLOCK_START, PLANNER_BLOCK_END

    engine = InstructionEngine(client, repo_root=tmp_path)
    targets = engine.target_paths()
    assert targets, client
    original = b"  # User guide\r\nKeep these exact bytes.  \r\n\r\n"
    for _, path in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(original)

    preview = engine.inject(dry_run=True)
    assert all(row["success"] and row["changed"] for row in preview.values())
    assert all(path.read_bytes() == original for _, path in targets)

    initial = engine.inject()
    assert all(row["success"] and row["changed"] for row in initial.values())
    after = {path: path.read_bytes() for _, path in targets}
    for _, path in targets:
        raw = after[path]
        assert raw.startswith(original)
        assert raw.count(PLANNER_BLOCK_START.encode()) == raw.count(PLANNER_BLOCK_END.encode()) == 1
        assert b"\n" not in raw.replace(b"\r\n", b"")
    if client == "claude":
        assert after[tmp_path / "CLAUDE.md"].count(b"# Local AI Hub Integration") == 1
    if client == "cursor":
        assert b"## Local AI Hub Project Planner" in after[tmp_path / ".cursorrules"]

    again = engine.inject()
    assert all(row["success"] and not row["changed"] for row in again.values())
    assert all(path.read_bytes() == raw for path, raw in after.items())
    removed = engine.remove()
    assert all(row["success"] and row["changed"] for row in removed.values())
    assert all(path.read_bytes() == original for _, path in targets)
    assert all(row["success"] and not row["changed"] for row in engine.remove().values())


@pytest.mark.parametrize("broken", [
    "<!-- BEGIN LOCAL AI HUB PLANNER -->\nmissing end",
    "<!-- END LOCAL AI HUB PLANNER -->\nmissing start",
    "<!-- BEGIN LOCAL AI HUB PLANNER -->\n<!-- BEGIN LOCAL AI HUB PLANNER -->\n"
    "<!-- END LOCAL AI HUB PLANNER -->\n<!-- END LOCAL AI HUB PLANNER -->",
])
def test_malformed_owned_markers_fail_closed_without_writing(tmp_path, broken):
    target = tmp_path / "AGENTS.md"
    original = ("# User\n" + broken + "\nKeep this.  \n").encode()
    target.write_bytes(original)
    engine = InstructionEngine("codex", repo_root=tmp_path)
    for operation in (engine.inject, engine.remove):
        assert operation()[str(target)]["success"] is False
        assert target.read_bytes() == original


def test_old_unmarked_guidance_and_duplicate_owned_blocks_preserve_outside_bytes(tmp_path):
    from local_ai_hub.repo_plan.host_adapters import PLANNER_BLOCK_START, PLANNER_BLOCK_END

    target = tmp_path / "AGENTS.md"
    # Historical orphaned copy is unmarked; it may be user-owned, never guess.
    prefix = b"  # Local AI Hub Integration\r\nLegacy unmarked content.  \r\n"
    middle = b"\r\n# User middle\n"
    suffix = b"\r\nKeep exact suffix.  \r\n\r\n"
    old = (PLANNER_BLOCK_START + "\r\nold guidance\r\n" + PLANNER_BLOCK_END).encode()
    target.write_bytes(prefix + old + middle + old + suffix)
    engine = InstructionEngine("codex", repo_root=tmp_path)
    assert engine.inject()[str(target)]["success"] is True
    after = target.read_bytes()
    assert after.startswith(prefix) and after.endswith(middle + suffix)
    assert after.count(PLANNER_BLOCK_START.encode()) == after.count(PLANNER_BLOCK_END.encode()) == 1
    assert b"old guidance" not in after
    assert engine.remove()[str(target)]["success"] is True
    assert target.read_bytes() == prefix + middle + suffix
    assert engine.remove()[str(target)]["changed"] is False
    assert target.read_bytes() == prefix + middle + suffix


def test_system_prompt_only_adapter_has_no_project_file_operations(tmp_path):
    engine = InstructionEngine("opencode", repo_root=tmp_path)
    assert engine.target_paths() == []
    assert engine.inject() == engine.remove() == {}
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("client", ["claude", "cursor", "windsurf"])
def test_plain_lf_reinjection_does_not_accumulate_adapter_guidance(tmp_path, client):
    engine = InstructionEngine(client, repo_root=tmp_path)
    for _, path in engine.target_paths():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# User guide\n")
    assert all(row["success"] for row in engine.inject().values())
    first = {path: path.read_bytes() for _, path in engine.target_paths()}
    for _ in range(3):
        assert all(row["success"] and not row["changed"] for row in engine.inject().values())
        assert all(path.read_bytes() == raw for path, raw in first.items())
