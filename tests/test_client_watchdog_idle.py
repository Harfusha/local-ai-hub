import threading
from types import SimpleNamespace

import local_ai_hub.client as client_module


def test_watchdog_waits_for_deadline_without_polling_when_not_cancellable(monkeypatch):
    waits = []
    waiting = threading.Event()

    class Event:
        def __init__(self):
            self.event = threading.Event()

        def set(self):
            self.event.set()

        def is_set(self):
            return self.event.is_set()

        def wait(self, timeout):
            waits.append(timeout)
            waiting.set()
            return self.event.wait(timeout)

    monkeypatch.setattr(client_module, "threading", SimpleNamespace(
        Event=Event, Thread=threading.Thread, Lock=threading.Lock,
    ))

    class Response:
        status = 200
        will_close = False

        def read(self):
            return b"ok"

    class Connection:
        sock = object()

        def send(self, data):
            pass

        def request(self, *args, **kwargs):
            assert waiting.wait(2)

        def getresponse(self):
            return Response()

        def close(self):
            pass

    client = object.__new__(client_module.HubClient)
    client._connection = lambda timeout: Connection()
    assert client._pooled_open("GET", "/", None, {}, 5) == b"ok"
    assert len(waits) == 1
    assert waits[0] > 1
