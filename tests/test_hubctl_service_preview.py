"""Service previews must never enter lifecycle operations."""
import sys

import pytest

from tools import hubctl


@pytest.mark.parametrize("action", ["start", "stop", "restart"])
def test_service_preview_does_not_touch_running_hub(monkeypatch, capsys, action):
    def forbidden(*args, **kwargs):
        pytest.fail("preview touched service lifecycle")

    monkeypatch.setattr(hubctl, "start", forbidden)
    monkeypatch.setattr(hubctl, "stop", forbidden)
    monkeypatch.setattr(sys, "argv", ["hubctl.py", action, "--dry-run"])
    assert hubctl.main() == 0
    assert f"Would {action} Local AI Hub" in capsys.readouterr().out
