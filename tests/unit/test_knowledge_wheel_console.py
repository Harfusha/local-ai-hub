import os
from types import SimpleNamespace

import pytest

from tools import knowledge_wheel_check as wheel


NAMES = ("local-ai-hub", "laya-dataset-merge", "tokcount", "trim-run",
         "repo-map", "local-ai-hub-business-export")


def _layout(base, names=NAMES):
    scripts = base / "site" / ("Scripts" if os.name == "nt" else "bin")
    scripts.mkdir(parents=True)
    for name in names:
        (scripts / (name + ".exe" if os.name == "nt" else name)).touch()
    (base / "pyproject.toml").write_text(
        "[project.scripts]\n" + "\n".join(f'{name} = "module:main"' for name in names),
        encoding="utf-8",
    )


def test_console_checks_use_installed_wrappers_and_safe_inputs(tmp_path, monkeypatch):
    _layout(tmp_path)
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout="wheel smoke" if "trim-run" in command[0] else "usage: tool")

    monkeypatch.setattr(wheel.subprocess, "run", run)
    assert wheel._installed_console_checks(tmp_path, {}) == list(NAMES)
    assert all(str(tmp_path / "site") == kwargs["env"]["PYTHONPATH"] for _, kwargs in calls)
    assert calls[3][0][1:] == [] and calls[3][1]["input"] == "wheel smoke\n"
    assert all(command[1:] == ["--help"] for index, (command, _) in enumerate(calls) if index != 3)


def test_console_checks_reject_missing_contract_or_wrapper(tmp_path):
    _layout(tmp_path, NAMES[:-1])
    with pytest.raises(ValueError, match="contracts differ"):
        wheel._installed_console_checks(tmp_path, {})
    (tmp_path / "pyproject.toml").write_text(
        "[project.scripts]\n" + "\n".join(f'{name} = "module:main"' for name in NAMES),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="missing: repo-map"):
        monkeypatch = pytest.MonkeyPatch()
        try:
            monkeypatch.setattr(wheel.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(
                returncode=0, stdout="usage: tool wheel smoke"))
            wheel._installed_console_checks(tmp_path, {})
        finally:
            monkeypatch.undo()
