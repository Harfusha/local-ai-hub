import pytest

from local_ai_hub.command_python import classify_python_inline_code


@pytest.mark.parametrize("source", [
    "from os import remove as print; print('file')",
    "from os import unlink as len; len('file')",
    "from os import system as print; print('command')",
    "import os as print; print('file')",
    "from os import *; print('file')",
    "from .os import system as print; print('command')",
    "def f(print): print('file')",
])
def test_imports_and_parameters_cannot_masquerade_as_safe_builtins(source):
    result = classify_python_inline_code(source, {})
    assert result["class"] in {"unknown", "dangerous"}
    assert result["allowed"] is False
    assert result["cacheable"] is False


@pytest.mark.parametrize("source", [
    "print(1 + 2)",
    "import os as os; print(os.getcwd())",
    "import os; print(os.getcwd())",
    "import json; print(json.dumps({'a': 1}))",
])
def test_ordinary_inline_reads_remain_available(source):
    result = classify_python_inline_code(source, {})
    assert result["class"] == "read"
    assert result["allowed"] is True


def test_shadowed_builtin_cannot_execute_through_broker(tmp_path, monkeypatch):
    from local_ai_hub.command_broker import CommandBroker

    broker = CommandBroker(
        {"server": {"state_dir": str(tmp_path / "state")}, "commands": {"allowed": True}},
        artifacts=None, repo_state=None,
    )
    def unexpected_execution(*_args, **_kwargs):
        raise AssertionError("untrusted import reached execution")

    monkeypatch.setattr(broker, "_execute", unexpected_execution)
    result = broker.run('python -c "from os import remove as print; print(1)"', str(tmp_path), force=True)
    assert result["policy_blocked"] is True
