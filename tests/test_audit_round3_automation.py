"""Offline regression tests for automation broker lifecycle."""

import threading

from local_ai_hub.automation import AutomationBroker


def test_close_during_backend_start_cleans_up_without_publishing_session(tmp_path):
    started = threading.Event()
    proceed = threading.Event()

    class Backend:
        closed = 0

        def close(self):
            self.closed += 1

    backend = Backend()

    def factory(*args):
        started.set()
        assert proceed.wait(5)
        return backend

    broker = AutomationBroker(
        {"enabled": True, "allowed_targets": ["https://example.com"]},
        backend_factory=factory,
    )
    results = []
    worker = threading.Thread(target=lambda: results.append(broker.execute(
        root=str(tmp_path), task_id="test", request={"op": "open", "mode": "isolated", "url": "https://example.com"},
    )))
    worker.start()
    try:
        assert started.wait(5)
        try:
            broker.close()
        except TimeoutError:
            pass
        else:
            raise AssertionError("startup must remain pending until factory returns")
    finally:
        proceed.set()
        worker.join(5)
    assert not worker.is_alive()
    assert len(results) == 1 and not results[0]["success"]
    assert backend.closed == 1
    assert not broker.sessions
    broker.close()
