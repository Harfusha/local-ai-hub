import pytest

from local_ai_hub.telemetry import TelemetryStore


@pytest.mark.parametrize("mode", ["full", "minimal"])
def test_stale_fallback_does_not_prove_zero_attempts(tmp_path, mode):
    store = TelemetryStore(tmp_path, enabled=True, mode=mode)
    try:
        store.record(event_type="inference", model="fixture", request_id="request",
                     cache_hit=True, coalesced=False, cache_layer="stale-on-error")
        assert store.flush(2)
        if mode == "full":
            row = store.report(scope="process")["by_model"][0]
            assert row["cache_or_coalesced_calls"] == 1
            assert row["confirmed_no_dispatch_calls"] == 0
            assert row["inference_attempts_status"] == "unknown"
            assert store.request_metrics("request")["inference_attempts_status"] == "unknown"
        else:
            assert store.summary()["inference_attempts_status"] == "unknown"
            assert store.realtime_summary()["inference_attempts_status"] == "unknown"
            assert store.summary()["cache_or_coalesced_events"] == 1
            assert store.summary()["confirmed_no_dispatch_events"] == 0
        store.record_stage(stage="inference_attempt", model="fixture", request_id="request",
                           success=False, error_type="http_503")
        assert store.flush(2)
        if mode == "full":
            row = store.report(scope="process")["by_model"][0]
            assert row["inference_attempts_status"] == "observed"
            assert store.request_metrics("request")["inference_attempts_status"] == "observed"
        else:
            assert store.summary()["inference_attempts_status"] == "observed"
    finally:
        store.close()


@pytest.mark.parametrize("mode", ["full", "minimal"])
@pytest.mark.parametrize(
    "cache_hit,coalesced,cache_layer",
    [(True, False, "exact"), (False, True, "single-flight")],
)
def test_confirmed_cache_or_coalescing_proves_no_dispatch(tmp_path, mode, cache_hit, coalesced, cache_layer):
    store = TelemetryStore(tmp_path, enabled=True, mode=mode)
    try:
        store.record(event_type="inference", model="fixture", request_id="request",
                     cache_hit=cache_hit, coalesced=coalesced, cache_layer=cache_layer)
        assert store.flush(2)
        if mode == "full":
            row = store.report(scope="process")["by_model"][0]
            assert row["cache_or_coalesced_calls"] == 1
            assert row["confirmed_no_dispatch_calls"] == 1
            assert row["inference_attempts_status"] == "observed_zero"
            assert store.request_metrics("request")["inference_attempts_status"] == "observed_zero"
        else:
            summary = store.summary()
            assert summary["cache_or_coalesced_events"] == 1
            assert summary["confirmed_no_dispatch_events"] == 1
            assert summary["inference_attempts_status"] == "observed_zero"
    finally:
        store.close()
