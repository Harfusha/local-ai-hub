"""Tests for Windows Named Pipe message framing and client/server IPC."""

import ctypes
import sys
import threading
import time
import uuid

import pytest

from src.local_ai_hub.named_pipe_ipc import (
    NamedPipeClient,
    NamedPipeMessage,
    NamedPipeServer,
)


def _wait_for_pipe(pipe):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    deadline = time.monotonic() + 5
    while True:
        if kernel32.WaitNamedPipeW(pipe, 100):
            return
        error = ctypes.get_last_error()
        if error not in (2, 121) or time.monotonic() >= deadline:
            raise ctypes.WinError(error)
        time.sleep(0.01)


def test_named_pipe_message_encode_decode():
    payload = {"action": "ping", "data": [1, 2, 3], "correlation_id": "req_99"}
    msg = NamedPipeMessage(payload=payload, correlation_id="req_99")
    encoded = msg.encode()

    assert len(encoded) > 4
    decoded, remaining = NamedPipeMessage.decode(encoded)
    assert decoded is not None
    assert decoded.payload == payload
    assert decoded.correlation_id == "req_99"
    assert remaining == b""


def test_named_pipe_client_server_ipc():
    if sys.platform != "win32":
        return

    test_pipe = r"\\.\pipe\local-ai-hub-test-ipc"

    def echo_handler(req: dict) -> dict:
        return {"echo": req.get("msg", ""), "status": "ok"}

    server = NamedPipeServer(pipe_name=test_pipe, handler=echo_handler)
    started = server.start()
    assert started is True

    try:
        _wait_for_pipe(test_pipe)
        client = NamedPipeClient(pipe_name=test_pipe)
        resp = client.call({"msg": "hello_pipe"})
        assert resp.get("status") == "ok"
        assert resp.get("echo") == "hello_pipe"
    finally:
        server.stop()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipes")
def test_response_survives_until_client_reads():
    pipe = rf"\\.\pipe\local-ai-hub-test-{uuid.uuid4().hex}"
    handled = threading.Event()

    def handle(_request):
        handled.set()
        return {"status": "ok"}

    server = NamedPipeServer(pipe_name=pipe, handler=handle)
    assert server.start()
    try:
        _wait_for_pipe(pipe)
        with open(pipe, "r+b", buffering=0) as client:
            client.write(NamedPipeMessage(payload={"action": "ping"}).encode())
            assert handled.wait(5)
            time.sleep(0.25)
            response = client.read(65536)
            message, remaining = NamedPipeMessage.decode(response)
            assert message is not None and message.payload == {"status": "ok"}
            assert remaining == b""
    finally:
        server.stop()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipes")
def test_stop_interrupts_client_that_does_not_read():
    pipe = rf"\\.\pipe\local-ai-hub-test-{uuid.uuid4().hex}"
    handled = threading.Event()

    def handle(_request):
        handled.set()
        return {"status": "ok"}

    server = NamedPipeServer(pipe_name=pipe, handler=handle)
    assert server.start()
    client = None
    try:
        _wait_for_pipe(pipe)
        client = open(pipe, "r+b", buffering=0)
        client.write(NamedPipeMessage(payload={"action": "ping"}).encode())
        assert handled.wait(5)
        time.sleep(0.25)
        server.stop()
        assert server._thread is not None and not server._thread.is_alive()
    finally:
        if client is not None:
            client.close()
        server.stop()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipes")
def test_stop_interrupts_waiting_for_client():
    pipe = rf"\\.\pipe\local-ai-hub-test-{uuid.uuid4().hex}"
    server = NamedPipeServer(pipe_name=pipe)
    assert server.start()
    try:
        _wait_for_pipe(pipe)
        server.stop()
        assert server._thread is not None and not server._thread.is_alive()
    finally:
        server.stop()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipes")
def test_stop_interrupts_client_that_does_not_send():
    pipe = rf"\\.\pipe\local-ai-hub-test-{uuid.uuid4().hex}"
    server = NamedPipeServer(pipe_name=pipe)
    assert server.start()
    client = None
    try:
        _wait_for_pipe(pipe)
        client = open(pipe, "r+b", buffering=0)
        server.stop()
        assert server._thread is not None and not server._thread.is_alive()
    finally:
        if client is not None:
            client.close()
        server.stop()
