import sys

import psutil
import pytest

from tools import service


@pytest.mark.parametrize("action", ["stop", "restart", "start", "uninstall", "install"])
def test_service_request_classifies_controller_without_logging_arguments(tmp_path, monkeypatch, action):
    monkeypatch.setattr(service, "STATE", tmp_path)
    monkeypatch.setattr(psutil.Process, "cmdline", lambda self: ["python", "tools/hubctl.py", "restart", "private"])
    service._record_service_request(action)
    line = (tmp_path / "supervisor.log").read_text(encoding="utf-8")
    assert f"service request action={action} pid=" in line
    assert "parent_pid=" in line and "caller=hubctl.py/restart" in line
    assert "private" not in line


def test_stop_still_works_with_inaccessible_parent_and_unwritable_log(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "STATE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["service.py", "stop"])
    monkeypatch.setattr(psutil.Process, "cmdline", lambda self: (_ for _ in ()).throw(psutil.AccessDenied()))
    (tmp_path / "supervisor.log").mkdir()
    called = []
    monkeypatch.setattr(service, "native_stop", lambda: called.append("stop") or {"success": True})
    assert service.main() == 0
    assert called == ["stop"]


def test_status_is_not_a_lifecycle_request(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "STATE", tmp_path)
    service._record_service_request("status")
    assert not (tmp_path / "supervisor.log").exists()
