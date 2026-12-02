from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices
from local_ai_hub.telemetry import TelemetryStore
from local_ai_hub.trace_context import scoped_observer


def test_report_counts_metadata_only_cache_decisions(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_stage(
            action="delegate:review",
            stage="cache_decision",
            error_type="new_exact_key",
            success=True,
        )
        store.flush(1)
        report = store.report(1)
    finally:
        store.close()

    assert report["cache_decisions"] == {"new_exact_key": 1}


@pytest.mark.parametrize(("hit", "coalesced", "origin", "layer", "expected_hit"), [
    (False, False, "ollama", "ollama", False),
    (False, True, "ollama", "single-flight", False),
    (True, False, "ollama", "exact", True),
    (True, True, "ollama", "single-flight", True),
    (False, False, "semantic", "semantic", True),
    (False, False, "stale", "stale-on-error", True),
    (False, True, "semantic", "single-flight", True),
    (False, True, "stale", "single-flight", True),
])
def test_generation_reports_cache_reads_separately_from_shared_compute(
    tmp_path, hit, coalesced, origin, layer, expected_hit,
):
    config = {
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 5},
        "models": {"fast_code": "local-model", "general": "local-model"},
        "hardware": {"profile": "balanced"},
        "_hardware": {"profile": "balanced", "ram": {"total_gb": 32}, "gpus": []},
        "token_saving": {"compact_responses": False},
    }
    set_operational_mode(tmp_path, "active")
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    runtime = MagicMock()
    scheduler = MagicMock()
    scheduler.status.return_value = {}
    service = LocalAIServices(
        config, runtime, scheduler, MagicMock(), MagicMock(), store, RepositoryTools(config),
    )
    service.generation_cache = MagicMock()
    service.generation_cache.get_or_compute.return_value = (
        {"success": True, "model": "local-model", "text": "answer", "_lah_cache_origin": origin},
        hit, coalesced,
    )
    trace = MagicMock()
    try:
        with scoped_observer(trace):
            result = service._generate(
                "local-model", "prompt", "system", 64, 0.0,
                source="delegate:general", priority=5,
            )
        assert result["cache_hit"] is expected_hit
        assert result["coalesced"] is coalesced
        assert result["cache_layer"] == layer
        assert (result["token_saving"]["local_compute_tokens_avoided_est"] > 0) is (
            expected_hit or coalesced
        )
        runtime.request.assert_not_called()
        decision = next(call.args[1] for call in trace.event.call_args_list if call.args[0] == "cache_decision")
        assert decision["cache_hit"] is expected_hit
        assert decision["coalesced"] is coalesced
        assert store.flush()
        assert store.summary(scope="process")["cache_domains"]["generation"] == {
            "events": 1, "hits": int(expected_hit), "coalesced": int(coalesced),
            "hit_rate": float(expected_hit),
        }
    finally:
        store.close()
