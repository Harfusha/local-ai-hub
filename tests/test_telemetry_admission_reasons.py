from local_ai_hub.telemetry import _safe_admission_reason, _safe_error_message


def test_gpu_contention_and_interrupted_attempt_are_classified():
    assert _safe_admission_reason("gpu_capacity_lease_blocked") == "gpu_capacity_lease_blocked"
    assert _safe_admission_reason("gpu_reservation_busy") == "gpu_reservation_busy"
    assert _safe_admission_reason("private detail") == ""
    assert _safe_error_message("private detail", error_type_override="model_attempt_interrupted") == (
        "model_attempt_interrupted: model attempt interrupted"
    )


def test_queue_full_preserves_only_allowlisted_scheduler_codes(tmp_path):
    from contextlib import closing

    from local_ai_hub.scheduler import QueueFullError
    from local_ai_hub.telemetry import TelemetryStore

    store = TelemetryStore(tmp_path / "telemetry", enabled=True)
    try:
        for operation, code in (("known", "resource_pressure"), ("unknown", "private_project_name")):
            exc = QueueFullError("private request text", reason=code)
            store.record_error(
                "ollama", operation, str(exc), error_type_override=type(exc).__name__,
                error_code_override=exc.reason, admission_reason=exc.admission["reason"],
            )
        assert store.flush(10)
        with closing(store._connect()) as con:
            messages = dict(con.execute("SELECT operation, safe_message FROM errors"))
    finally:
        store.close()

    assert messages["known"].endswith(" (resource_pressure)")
    assert "private" not in repr(messages)
