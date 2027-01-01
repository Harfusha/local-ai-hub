from types import SimpleNamespace

import pytest

from local_ai_hub.service_code_assist import compress
from local_ai_hub.request_budget import _compression_workflow_allowance


@pytest.mark.parametrize("enabled", [False, True])
def test_compression_uses_classical_gate_independently_of_legacy_laya(tmp_path, enabled):
    calls = []

    def evaluate(operation, **kwargs):
        calls.append((operation, kwargs))
        return "compact"

    services = SimpleNamespace(
        config={"laya": {"enabled": False}, "decision_ml": {"enabled": enabled},
                "models": {"general": "fixture"}, "token_saving": {"compression_chunk_tokens": 512}},
        deterministic=None,
        artifacts=SimpleNamespace(compact=lambda result, **kwargs: result),
        laya_advisory_available=lambda: enabled,
        evidence_store=SimpleNamespace(get_many=lambda ids, **kwargs: [
            {"success": True, "evidence_id": item, "root": str(tmp_path), "stale": False} for item in ids]),
        evaluate_laya_advisory=evaluate,
        _generate=lambda *args, **kwargs: {"success": True, "text": "summary"},
    )
    result = compress(services, {"text": "project evidence " * 1000, "target_tokens": 128,
                                 "root": str(tmp_path), "evidence_ids": ["evidence-1"]})
    assert result["success"]
    assert bool(calls) is enabled
    if enabled:
        assert calls[0][0]["decision"]["category"] == "context_budget"
        assert calls[0][1]["baseline"]["method"] == "compression_chunk_budget"


def test_compression_budget_reserves_for_classical_chunking():
    config = {"laya": {"enabled": False}, "decision_ml": {"enabled": True},
              "token_saving": {"compression_chunk_tokens": 2048}}
    payload = {"text": "project evidence " * 1000, "root": "fixture", "evidence_ids": ["evidence-1"]}
    enabled = _compression_workflow_allowance(config, payload)
    config["decision_ml"]["enabled"] = False
    disabled = _compression_workflow_allowance(config, payload)
    assert enabled[0] > disabled[0]
    assert enabled[1] >= disabled[1]
