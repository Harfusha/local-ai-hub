"""Rollback snapshots reject source/copy drift before publishing a manifest."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest


ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "rollback_snapshot.py"
COMPLETE_COVERAGE = ("code", "config", "state")


@pytest.fixture
def rollback_snapshot_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rollback_snapshot_copy_consistency", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _roots(tmp_path: Path) -> tuple[dict[str, Path], Path]:
    code = tmp_path / "code"
    code.mkdir()
    source = code / "module.py"
    source.write_text("value = 'original'\n", encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text("[hub]\nmode = 'active'\n", encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    (state / "state.db").write_bytes(b"state")
    return {"code": code, "config": config, "state": state}, source


def _assert_failed_snapshot(module: ModuleType, output: Path, roots: dict[str, Path]) -> None:
    with pytest.raises(module.SnapshotError):
        module.create_snapshot(
            output, roots, coverage=COMPLETE_COVERAGE, service_stopped=True,
        )
    assert not output.exists()


def test_snapshot_rejects_copy_that_silently_drops_source_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rollback_snapshot_module: ModuleType,
) -> None:
    module = rollback_snapshot_module
    roots, source = _roots(tmp_path)
    original_copy = module._copy

    def dropping_copy(source_root: Path, destination: Path, kind: str) -> None:
        original_copy(source_root, destination, kind)
        if source_root == roots["code"]:
            (destination / source.name).unlink()

    monkeypatch.setattr(module, "_copy", dropping_copy)
    output = tmp_path / "snapshot-dropped-file"
    _assert_failed_snapshot(module, output, roots)
    assert source.read_text(encoding="utf-8") == "value = 'original'\n"


def test_snapshot_rejects_source_change_during_its_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rollback_snapshot_module: ModuleType,
) -> None:
    module = rollback_snapshot_module
    roots, source = _roots(tmp_path)
    original_copy = module._copy
    changed = False

    def changing_copy(source_root: Path, destination: Path, kind: str) -> None:
        nonlocal changed
        if source_root == roots["code"] and not changed:
            changed = True
            source.write_text("value = 'changed during copy'\n", encoding="utf-8")
        original_copy(source_root, destination, kind)

    monkeypatch.setattr(module, "_copy", changing_copy)
    output = tmp_path / "snapshot-source-changed-during-copy"
    _assert_failed_snapshot(module, output, roots)
    assert source.read_text(encoding="utf-8") == "value = 'changed during copy'\n"


@pytest.mark.parametrize("later_root", ["config", "state"])
def test_snapshot_rechecks_earlier_code_after_later_root_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rollback_snapshot_module: ModuleType,
    later_root: str,
) -> None:
    module = rollback_snapshot_module
    roots, source = _roots(tmp_path)
    original_copy = module._copy
    changed = False

    def changing_later_copy(source_root: Path, destination: Path, kind: str) -> None:
        nonlocal changed
        original_copy(source_root, destination, kind)
        if source_root == roots[later_root] and not changed:
            changed = True
            source.write_text(f"value = 'changed during {later_root} copy'\n", encoding="utf-8")

    monkeypatch.setattr(module, "_copy", changing_later_copy)
    output = tmp_path / f"snapshot-code-changed-during-{later_root}-copy"
    _assert_failed_snapshot(module, output, roots)
    assert changed
    assert source.read_text(encoding="utf-8") == f"value = 'changed during {later_root} copy'\n"


def test_snapshot_still_accepts_one_combined_root_for_full_coverage(
    tmp_path: Path, rollback_snapshot_module: ModuleType,
) -> None:
    module = rollback_snapshot_module
    combined = tmp_path / "combined"
    combined.mkdir()
    (combined / "code.py").write_text("value = 1\n", encoding="utf-8")
    (combined / "config.toml").write_text("[hub]\n", encoding="utf-8")
    (combined / "state.db").write_bytes(b"state")
    output = tmp_path / "snapshot-combined"

    created = module.create_snapshot(
        output, {"combined": combined}, coverage=COMPLETE_COVERAGE, service_stopped=True,
    )

    assert created == output
    assert (output / "manifest.json").is_file()
    assert (output / "payload" / "000" / "code.py").read_text(encoding="utf-8") == "value = 1\n"
