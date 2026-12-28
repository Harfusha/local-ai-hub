import psutil
import pytest

from tools import service


class _Ancestor:
    def __init__(self, pid, argv, parent=None):
        self.pid = pid
        self._argv = argv
        self._parent = parent

    def parent(self):
        return self._parent

    def cmdline(self):
        if self._argv is None:
            raise psutil.AccessDenied(self.pid)
        return self._argv


def test_venv_wrappers_preserve_restart_identity_and_redact_all_arguments(tmp_path, monkeypatch):
    editor = _Ancestor(10, ["codex.exe", "--token", "private"])
    shell = _Ancestor(20, ["pwsh.exe", "-Command", "private"], editor)
    ctl = ["python.exe", "-X", "utf8", "tools/hubctl.py", "--config", "private", "restart"]
    controller = _Ancestor(30, ctl, _Ancestor(31, ctl, shell))
    launcher = _Ancestor(40, [".venv/Scripts/python.exe", "tools/service.py", "stop"], controller)
    monkeypatch.setattr(psutil, "Process", lambda pid: _Ancestor(pid, [], launcher))
    monkeypatch.setattr(service, "STATE", tmp_path)
    for action in ("stop", "start"):
        service._record_service_request(action)
    lines = (tmp_path / "supervisor.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    for line in lines:
        assert "caller=hubctl.py/restart" in line
        assert "ancestry=service.py:40,hubctl.py/restart:30,hubctl.py/restart:31,pwsh:20,codex:10" in line
        assert "private" not in line and "token" not in line


def test_bounded_walk_skips_inaccessible_parent_and_handles_cycle(tmp_path, monkeypatch):
    shell = _Ancestor(30, ["pwsh.exe"])
    shell._parent = shell
    monkeypatch.setattr(psutil, "Process", lambda pid: _Ancestor(pid, [], _Ancestor(40, None, shell)))
    monkeypatch.setattr(service, "STATE", tmp_path)
    service._record_service_request("stop")
    line = (tmp_path / "supervisor.log").read_text(encoding="utf-8")
    assert "caller=pwsh ancestry=other:40,pwsh:30" in line
    assert line.count("pwsh:30") <= 5


@pytest.mark.parametrize(("argv", "expected"), [
    (["python", "-c", "private", "tools/hubctl.py", "restart"], "python"),
    (["python", "other.py", "tools/hubctl.py", "stop"], "python"),
    (["python", "-m", "pytest", "private"], "pytest"),
    (["python3.13", "tools/desktop.py", "--bridge"], "desktop.py"),
    (["pythonw.exe", "-B", "tools/hubctl.py", "--json", "start"], "hubctl.py/start"),
    (["private.exe", "tools/hubctl.py"], "other"),
])
def test_only_known_entry_points_are_classified(argv, expected):
    assert service._service_caller_tag(argv) == expected
