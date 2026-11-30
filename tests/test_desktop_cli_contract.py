"""The native desktop has one current CLI entry point."""

import ast
import sys

import pytest

from tools import hubctl
from tools.desktop_operator import build_argv, catalog
from tools.hubctl import main


def test_cli_options_stay_in_native_parity_inventory():
    source = (hubctl.ROOT / "tools" / "hubctl.py").read_text(encoding="utf-8")
    parser = ast.parse(source)
    options = {
        argument.value
        for node in ast.walk(parser)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_argument"
        for argument in node.args
        if isinstance(argument, ast.Constant)
        and isinstance(argument.value, str)
        and argument.value.startswith("-")
    }
    parity = (hubctl.ROOT / "docs" / "DESKTOP_PARITY.md").read_text(encoding="utf-8")
    crosswalk = parity.split("## CLI option contract crosswalk", 1)[1].split("\n## ", 1)[0]
    missing = sorted(option for option in options if f"`{option}`" not in crosswalk)

    assert not missing, f"CLI options missing from native parity crosswalk: {missing}"


def test_cli_actions_stay_in_native_parity_inventory():
    source = (hubctl.ROOT / "tools" / "hubctl.py").read_text(encoding="utf-8")
    parser = ast.parse(source)
    actions = {
        option.value
        for node in ast.walk(parser)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_argument"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "action"
        for keyword in node.keywords
        if keyword.arg == "choices" and isinstance(keyword.value, (ast.List, ast.Tuple))
        for option in keyword.value.elts
        if isinstance(option, ast.Constant) and isinstance(option.value, str)
    }
    parity = (hubctl.ROOT / "docs" / "DESKTOP_PARITY.md").read_text(encoding="utf-8")
    inventory = parity.split("## CLI entrypoint inventory", 1)[1].split("\n## ", 1)[0]
    documented = set()
    for line in inventory.splitlines():
        cells = [cell.strip() for cell in line.split("|")[1:-1]]
        if len(cells) >= 3 and cells[0].startswith("`") and cells[0].endswith("`"):
            documented.add(cells[0][1:-1])

    assert actions <= documented, f"CLI actions missing from native parity inventory: {sorted(actions - documented)}"
    assert documented - actions == {"caveman-compress"}
    assert "Retired alias" in inventory and "no compatibility path" in inventory


@pytest.mark.parametrize("retired_alias", ["dashboard", "caveman-compress"])
def test_retired_cli_aliases_are_removed(monkeypatch, capsys, retired_alias):
    monkeypatch.setattr(sys, "argv", ["hubctl", retired_alias])

    with pytest.raises(SystemExit) as raised:
        main()

    assert raised.value.code == 2
    assert f"invalid choice: '{retired_alias}'" in capsys.readouterr().err


def test_desktop_launcher_does_not_use_unversioned_install(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(hubctl, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["hubctl", "desktop"])
    monkeypatch.setattr(hubctl.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("launched retired binary"))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "9.9.9"\n', encoding="utf-8")
    legacy = tmp_path / "bin" / ("local-ai-hub-desktop.exe" if hubctl.os.name == "nt" else "local-ai-hub-desktop")
    legacy.parent.mkdir()
    legacy.write_bytes(b"old binary")

    assert main() == 1
    assert "Desktop binary missing" in capsys.readouterr().err


def test_knowledge_mutations_use_separate_retry_ids_and_batch_recovery_reuses_id():
    source = (hubctl.ROOT / "desktop" / "src" / "views" / "knowledge.rs").read_text(encoding="utf-8")
    assert '"operation-id":self.knowledge_init_operation_id' in source
    assert '"operation-id":self.knowledge_save_operation_id' in source
    assert '"operation-id":self.knowledge_review_operation_id' in source
    assert source.count('"operation-id":self.knowledge_batch_operation_id') == 2
    # The primary handoff UI now gets an immutable generated receipt from the
    # scoped workflow. Executable Rust tests cover identity stability across
    # repeated previews and unknown resume outcomes.
    assert "self.knowledge_workflow.export_fields()" in source
    assert "self.knowledge_workflow.resume_fields()" in source
    assert "knowledge_handoff_export_operation_id" not in source
    assert "self.knowledge_operation_id" not in source
    assert "knowledge_handoff_resume_operation_id" not in source

    resume = next(
        operation for operation in catalog()["operations"]
        if operation["name"] == "Handoff resume apply"
    )
    assert "operation-id" not in {field["name"] for field in resume["fields"]}


def test_native_handoff_generated_receipts_preserve_create_and_retry_protocol(tmp_path):
    fields = {
        "task-id": "task-a", "expected-revision": "", "preview-digest": "a" * 64,
        "operation-id": "desktop-export-1-2-3", "include-historical-verification": False,
    }
    request = {"name": "Handoff export apply", "root": str(tmp_path), "fields": fields,
               "confirmed": True}
    first, operation = build_argv(request)
    retry, retry_operation = build_argv(request)
    assert first == retry
    assert operation == retry_operation
    assert "--expected-revision=" in first  # Initial handoffs deliberately have no previous revision.
    assert "--operation-id=desktop-export-1-2-3" in first
    assert "--preview-digest=" + "a" * 64 in first
    assert "--task-id=task-a" in first
    assert operation.mutation
