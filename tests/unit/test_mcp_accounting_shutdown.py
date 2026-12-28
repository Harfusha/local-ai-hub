from local_ai_hub.mcp_accounting import _ProtocolAccountingReporter


def test_accounting_close_counts_unsent_queue_without_extra_requests(monkeypatch):
    reporter = _ProtocolAccountingReporter()
    sent = []
    monkeypatch.setattr(reporter, "_send_batch", lambda batch: sent.extend(batch))
    for index in range(100):
        reporter._queue.put_nowait(({"index": index}, None))
    reporter.close()
    assert len(sent) == 64
    assert reporter.diagnostic_snapshot(enabled=True)["dropped_events"] == 36
    assert reporter._queue.empty()


def test_worker_finishes_queue_after_close_join_timeout(monkeypatch):
    reporter = _ProtocolAccountingReporter()
    sent = []
    monkeypatch.setattr(reporter, "_send_batch", lambda batch: sent.extend(batch))
    for index in range(100):
        reporter._queue.put_nowait(({"index": index}, None))
    # Simulate the worker returning from an in-flight send after close timed out.
    reporter._closed = True
    reporter._stop.set()
    reporter._run()
    assert len(sent) == 64
    assert reporter.diagnostic_snapshot(enabled=True)["dropped_events"] == 36
    assert reporter._queue.empty()
