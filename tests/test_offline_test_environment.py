import os
import socket
import sys

import pytest

from tests.offline_support import OFFLINE_ENVIRONMENT


def test_test_dependencies_are_explicitly_offline():
    assert {key: os.environ.get(key) for key in OFFLINE_ENVIRONMENT} == OFFLINE_ENVIRONMENT


@pytest.mark.parametrize("event,arguments", [
    ("socket.getaddrinfo", ("vendor.example.invalid", 443, 0, 0, 0)),
    ("socket.connect", (None, ("203.0.113.1", 443))),
    ("socket.sendto", (None, ("203.0.113.1", 443))),
])
def test_offline_guard_rejects_external_access_before_dispatch(event, arguments):
    with pytest.raises(PermissionError, match="Offline tests prohibit"):
        sys.audit(event, *arguments)


def test_offline_guard_keeps_real_loopback_transport():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        with socket.create_connection(listener.getsockname(), timeout=2) as client:
            connection, _ = listener.accept()
            with connection:
                client.sendall(b"local-only")
                assert connection.recv(32) == b"local-only"
