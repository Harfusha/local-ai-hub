from local_ai_hub.telemetry import TelemetryStore
from local_ai_hub.telemetry_cache import http_cache_observation, timeline_cache_observation


def test_http_cache_observation_uses_only_explicit_metadata():
    assert http_cache_observation({"response": "cached"}) == {
        "cache_hit": None, "coalesced": None, "cache_layer": "",
    }
    assert http_cache_observation({"_local_ai_cache": {
        "hit": False, "coalesced": True, "layer": "single-flight",
    }}) == {"cache_hit": False, "coalesced": True, "cache_layer": "single-flight"}
    assert http_cache_observation({"cache_hit": "false"})["cache_hit"] is None


def test_timeline_preserves_http_cache_evidence_and_unknown(tmp_path):
    store = TelemetryStore(tmp_path)
    try:
        store.record_http(action="/api/reason", **http_cache_observation({}))
        store.record_http(action="/api/reason", **http_cache_observation({
            "_local_ai_cache": {"hit": False, "coalesced": True, "layer": "single-flight"},
        }))
        store.record_http(action="/api/reason", **http_cache_observation({
            "_local_ai_cache": {"hit": True, "coalesced": False, "layer": "exact"},
        }))
        rows = store.get_timeline_page(limit=10, event_type="http")["timeline"]
        assert [(r["cache_hit"], r["coalesced"], r["cache_layer"]) for r in rows] == [
            (None, None, None), (False, True, "single-flight"), (True, False, "exact"),
        ]
    finally:
        store.close()


def test_unrecognized_layer_does_not_prove_a_cache_miss():
    assert timeline_cache_observation("http", 0, 0, "custom")["cache_hit"] is None
    assert timeline_cache_observation("stage", 1, 1, "exact")["cache_hit"] is None


def test_live_telemetry_distinguishes_measured_cache_miss_from_unknown(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, mode="full")
    try:
        store.record(event_type="inference")
        store.record(event_type="inference", cache_hit=False, coalesced=False,
                     success=False, cache_read_tokens=0)

        events = store.live(compact=True)["events"]

        assert events[0].get("cache_hit_measured") is None
        assert events[0].get("coalesced_measured") is None
        assert events[0].get("success_measured") == 0
        assert events[0].get("success") is None
        assert events[0].get("cache_read_tokens_measured") is None
        assert events[1]["cache_hit_measured"] == 1
        assert events[1]["coalesced_measured"] == 1
        assert events[1]["success_measured"] == 1
        assert events[1]["cache_read_tokens_measured"] == 1
        assert events[1]["cache_hit"] == 0
        assert events[1]["coalesced"] == 0
        assert events[1]["success"] == 0
        assert events[1]["cache_read_tokens"] == 0
    finally:
        store.close()
