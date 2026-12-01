"""Network boundary for offline tests; local HTTP/MCP integration stays real."""
from __future__ import annotations

import ipaddress
import socket
import sys


OFFLINE_ENVIRONMENT = {
    "PIP_NO_INDEX": "1",
    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    "UV_OFFLINE": "1",
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "SERENA_USAGE_REPORTING": "false",
}
_active = False
_registered = False


def _local_host(host: object) -> bool:
    if host is None or host in ("", "localhost", b"localhost"):
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="replace")
    if not isinstance(host, str):
        return False
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


def _audit_network(event: str, arguments: tuple[object, ...]) -> None:
    if not _active:
        return
    if event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}:
        host = arguments[0]
    elif event in {"socket.connect", "socket.sendto", "socket.sendmsg"}:
        address = arguments[1]
        if address is None and getattr(arguments[0], "family", None) == socket.AF_UNIX:
            return  # Connected Unix sockets carry subprocess file descriptors.
        if isinstance(address, (str, bytes)):
            return  # Unix-domain sockets are local filesystem IPC.
        if not isinstance(address, tuple) or not address:
            raise PermissionError("Offline tests require a local socket destination")
        host = address[0]
    else:
        return
    if not _local_host(host):
        raise PermissionError("Offline tests prohibit external network access")


def enable() -> None:
    global _active, _registered
    if not _registered:
        sys.addaudithook(_audit_network)
        _registered = True
    _active = True


def disable() -> None:
    global _active
    _active = False
