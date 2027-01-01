import sqlite3

import pytest

from local_ai_hub.laya_training_collector import _persist_shared_embedding


def _error(code):
    error = sqlite3.OperationalError("synthetic database failure")
    error.sqlite_errorcode = code
    return error


def test_capture_retries_only_enqueue_after_record_was_saved():
    class Pipeline:
        records = 0
        queues = 0

        def record(self, sample, *, capture_authorized):
            assert capture_authorized is True
            self.records += 1
            return {"record_id": "fixture", "stage": "raw", "duplicate": False}

        def enqueue_teacher(self, record, task, *, capture_authorized):
            assert (record, task, capture_authorized) == ("fixture", "embedding", True)
            self.queues += 1
            if self.queues == 1:
                raise _error(sqlite3.SQLITE_BUSY)

    pipeline = Pipeline()
    assert _persist_shared_embedding(pipeline, {}) == "persisted"
    assert (pipeline.records, pipeline.queues) == (1, 2)


@pytest.mark.parametrize(("code", "attempts"), [(sqlite3.SQLITE_LOCKED, 3), (sqlite3.SQLITE_READONLY, 1)])
def test_capture_stops_on_permanent_error_or_retry_limit(code, attempts):
    class Pipeline:
        calls = 0

        def record(self, sample, *, capture_authorized):
            self.calls += 1
            raise _error(code)

    pipeline = Pipeline()
    with pytest.raises(sqlite3.OperationalError):
        _persist_shared_embedding(pipeline, {})
    assert pipeline.calls == attempts
