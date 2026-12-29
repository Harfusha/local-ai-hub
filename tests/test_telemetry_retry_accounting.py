import pytest

from local_ai_hub.telemetry_events import TelemetryEventMixin


@pytest.mark.parametrize(
    ("fields", "expected", "measured"),
    [
        ({}, 0, False),
        ({"retry_count": None}, 0, False),
        ({"retry_count": 0}, 0, True),
        ({"retry_count": 3, "retry_count_measured": True}, 3, True),
        ({"retry_count": 3, "retry_count_measured": False}, 0, False),
        ({"retry_count": True}, 0, False),
        ({"retry_count": -1}, 0, False),
        ({"retry_count": 2**31}, 0, False),
    ],
)
def test_tool_accounting_preserves_only_measured_retries(fields, expected, measured):
    class Recorder(TelemetryEventMixin):
        def record(self, **event):
            self.event = self._clean_event(event)
            return True

    recorder = Recorder()
    assert recorder.record_tool_accounting({
        "tool": "local_ai_repo", "operation": "solve", **fields,
    })
    assert recorder.event["retry_count"] == expected
    assert bool(recorder.event["retry_count_measured"]) is measured
