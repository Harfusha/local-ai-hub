from local_ai_hub.telemetry import _safe_admission_reason, _safe_error_message


def test_gpu_contention_and_interrupted_attempt_are_classified():
    assert _safe_admission_reason("gpu_capacity_lease_blocked") == "gpu_capacity_lease_blocked"
    assert _safe_admission_reason("gpu_reservation_busy") == "gpu_reservation_busy"
    assert _safe_admission_reason("private detail") == ""
    assert _safe_error_message("private detail", error_type_override="model_attempt_interrupted") == (
        "model_attempt_interrupted: model attempt interrupted"
    )
