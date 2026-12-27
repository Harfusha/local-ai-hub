from types import SimpleNamespace

import psutil
import pytest

from tools import desktop_offline_projects as offline


@pytest.mark.parametrize("listeners,expected", [([], True), ([12345], False), ([45678], True)])
def test_windows_listener_table_must_confirm_absence(monkeypatch, listeners, expected):
    monkeypatch.setattr(offline, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(psutil, "net_connections", lambda **_: [
        SimpleNamespace(status=psutil.CONN_LISTEN, laddr=("127.0.0.1", port)) for port in listeners
    ])
    client = SimpleNamespace(base_url="http://127.0.0.1:12345", _http_port=12345)
    assert offline.listener_confirmed_absent(client) is expected


def test_listener_table_failure_is_not_absence(monkeypatch):
    monkeypatch.setattr(offline, "sys", SimpleNamespace(platform="win32"))

    def denied(**_kwargs):
        raise psutil.AccessDenied()

    monkeypatch.setattr(psutil, "net_connections", denied)
    client = SimpleNamespace(base_url="http://127.0.0.1:12345", _http_port=12345)
    assert offline.listener_confirmed_absent(client) is False
