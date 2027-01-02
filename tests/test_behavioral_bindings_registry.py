"""Behavioral binding aggregation must not silently overwrite evidence."""

import pytest

from tools import behavioral_bindings_registry as registry
from tools.behavioral_bindings_registry import load_reviewed, merge_reviewed


def test_merge_rejects_duplicate_and_invalid_bindings():
    binding = ("tests/test_example.py::test_example", "/example", "Returns example.")
    with pytest.raises(ValueError, match="duplicate"):
        merge_reviewed([{"HTTP GET::/example": binding}, {"HTTP GET::/example": binding}])
    with pytest.raises(ValueError, match="invalid"):
        merge_reviewed([{"HTTP GET::/example": ("", "/example", "Returns example.")}])


def test_adjacent_bindings_do_not_overlap_base():
    base = {"test-only": ("tests/test_example.py::test_example", "/example", "Returns example.")}
    merged = load_reviewed(base)
    assert merged["test-only"] == base["test-only"]
    assert len(merged) > len(base)


def test_source_snapshot_rejects_changes_and_new_bindings(tmp_path, monkeypatch):
    tools = tmp_path / "tools"
    tools.mkdir()
    registry_path = tools / "behavioral_bindings_registry.py"
    registry_path.write_text("# registry", encoding="utf-8")
    (tools / "behavioral_surface_gate.py").write_text("# gate", encoding="utf-8")
    binding = tools / "behavioral_bindings_example.py"
    binding.write_text('REVIEWED = {"op": ("selector", "marker", "claim")}\n', encoding="utf-8")
    monkeypatch.setattr(registry, "__file__", str(registry_path))
    monkeypatch.setattr(registry, "_LOADED_SNAPSHOT", None)
    assert registry.load_reviewed({})["op"] == ("selector", "marker", "claim")
    assert registry.bindings_unchanged()
    binding.write_text("# changed", encoding="utf-8")
    assert not registry.bindings_unchanged()
    binding.write_text('REVIEWED = {"op": ("selector", "marker", "claim")}\n', encoding="utf-8")
    assert registry.bindings_unchanged()
    (tools / "behavioral_bindings_new.py").write_text("REVIEWED = {}", encoding="utf-8")
    assert not registry.bindings_unchanged()


def test_source_snapshot_includes_gate_and_registry(tmp_path, monkeypatch):
    registry_path = tmp_path / "behavioral_bindings_registry.py"
    registry_path.write_text("# registry", encoding="utf-8")
    gate_path = tmp_path / "behavioral_surface_gate.py"
    gate_path.write_text("# gate", encoding="utf-8")
    monkeypatch.setattr(registry, "__file__", str(registry_path))
    monkeypatch.setattr(registry, "_LOADED_SNAPSHOT", None)
    registry.load_reviewed({})
    gate_path.write_text("# changed", encoding="utf-8")
    assert not registry.bindings_unchanged()
    gate_path.write_text("# gate", encoding="utf-8")
    registry_path.write_text("# changed", encoding="utf-8")
    assert not registry.bindings_unchanged()


def test_executable_binding_source_is_rejected_without_running(tmp_path, monkeypatch):
    tools = tmp_path / "tools"
    tools.mkdir()
    registry_path = tools / "behavioral_bindings_registry.py"
    registry_path.write_text("# registry", encoding="utf-8")
    (tools / "behavioral_surface_gate.py").write_text("# gate", encoding="utf-8")
    marker = tmp_path / "executed"
    (tools / "behavioral_bindings_example.py").write_text(
        f'from pathlib import Path\nPath({str(marker)!r}).write_text("ran")\n'
        'REVIEWED = {"op": ("selector", "marker", "claim")}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "__file__", str(registry_path))
    monkeypatch.setattr(registry, "_LOADED_SNAPSHOT", None)

    with pytest.raises(ValueError, match="only literal assignments"):
        registry.load_reviewed({})
    assert not marker.exists()
