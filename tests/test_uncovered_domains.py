from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock
from local_ai_hub.services import LocalAIServices
from local_ai_hub.rag import RAGStore
from local_ai_hub.telemetry import TelemetryStore


def test_vision_service(tmp_path: Path) -> None:
    img_file = tmp_path / "test.png"
    img_file.write_bytes(b"\x89PNG\r\n\x1a\nfakeimagebytes")

    runtime = MagicMock()
    runtime.request = MagicMock(return_value={
        "response": '{"summary":"visual inspection","findings":[],"unknowns":[],"recommended_checks":[]}',
    })
    generation_response = runtime.request.return_value
    def request(endpoint, payload=None, timeout=None, **_kwargs):
        if endpoint == "/api/show":
            return {"capabilities": ["completion", "vision"]}
        return generation_response
    runtime.request.side_effect = request

    services = LocalAIServices(
        config={"server": {"state_dir": str(tmp_path)}, "models": {"vision": "qwen3-vl:4b"}},
        runtime=runtime,
        scheduler=MagicMock(),
        embeddings=MagicMock(),
        artifacts=MagicMock(),
        telemetry=MagicMock(),
        repo_tools=MagicMock(),
        deterministic=None,
    )
    from tests.capability_evidence_support import identity, write_generation_evidence

    apply_payload = services.model_policy.apply_payload

    def apply_qualified_payload(model, payload, **kwargs):
        result = apply_payload(model, payload, **kwargs)
        write_generation_evidence(
            services.config, model_name=model, source="vision",
            system=str(result[0].get("system", "")), payload=result[0], modality="vision",
            max_output_tokens=2048,
        )
        return result

    services.model_policy.apply_payload = apply_qualified_payload
    services.scheduler.submit.side_effect = lambda _model, *, execute, **_kwargs: execute()
    runtime.execution_identity.return_value = {
        **identity(), "runtime_version": "test-runtime.1", "device": "cpu", "device_kind": "cpu",
    }
    runtime.model_digest.return_value = "a" * 64

    res = services.vision(
        {
            "image": str(img_file),
            "prompt": "What is in this image?",
        },
    )

    assert res["success"] is True, res
    assert res["review"]["summary"] == "visual inspection"
    assert res["response"] == '{"summary":"visual inspection","findings":[],"unknowns":[],"recommended_checks":[]}'
    assert runtime.request.called
    req_payload = runtime.request.call_args[0][1]
    assert len(req_payload["images"]) == 1
    assert req_payload["prompt"].startswith("What is in this image?")


def test_docset_rag(tmp_path: Path) -> None:
    config = {
        "server": {"state_dir": str(tmp_path)},
        "rag": {"chunk_chars": 500, "chunk_overlap_chars": 50},
    }
    rag = RAGStore(config=config)
    rag.index = MagicMock(return_value={"success": True, "indexed": 5, "workspace": "docset:pandas"})
    rag.search = MagicMock(return_value={"success": True, "results": [{"path": "api.md", "text": "DataFrame"}]})

    idx_res = rag.docset_index("pandas", root=str(tmp_path))
    assert idx_res["success"] is True
    rag.index.assert_called_once_with(str(tmp_path), workspace="docset:pandas")

    search_res = rag.docset_search("pandas", query="DataFrame")
    assert search_res["success"] is True
    rag.search.assert_called_once_with("DataFrame", workspace="docset:pandas", top_k=8, use_reranker=True)


def test_telemetry_timeline(tmp_path: Path) -> None:
    telemetry = TelemetryStore(
        state_dir=tmp_path,
        flush_interval_seconds=0.01,
        max_events=100,
    )
    try:
        # Record some events
        telemetry.record_http(
            request_id="req-1",
            agent="agent-a",

            action="local_ai_command",
            status_code=200,
            duration_ms=45.2,
            success=True,
        )
        telemetry.record_http(
            request_id="req-2",
            agent="agent-b",

            action="local_ai_repo",
            status_code=200,
            duration_ms=12.5,
            success=True,
        )
        assert telemetry.flush(), "telemetry writer did not acknowledge the recorded events"

        timeline = telemetry.get_timeline_page(limit=10, event_type="http")["timeline"]
        assert len(timeline) >= 2
        actions = [item["action"] for item in timeline]
        assert "local_ai_command" in actions
        assert "local_ai_repo" in actions
        assert timeline[0]["timestamp"] > 0
    finally:
        telemetry.close()
