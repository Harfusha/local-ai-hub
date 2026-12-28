"""Failed benchmark windows remain distinguishable without inventing allocation."""
from types import SimpleNamespace
from unittest.mock import Mock
import json
import pytest
from local_ai_hub.benchmark import HardwareBenchmarkRunner


def assert_unknown_context(result, requested):
    assert result["requested_context_tokens"] == requested
    assert result["context_qualified"] is False
    assert result["context_qualification_status"] == "unknown"
    assert "loaded_model_context_tokens" not in result


def test_exact_unsupported_native_windows_retained_in_result_history_and_summary(tmp_path):
    runtime, scheduler = Mock(), Mock()
    runner = HardwareBenchmarkRunner(tmp_path/"history.json", runtime=runtime, scheduler=scheduler)
    for context in (65536, 131072, 262144):
        result = runner.run(model="ordinary:fixture", prompt="private synthetic prompt", context_tokens=context)
        assert result["success"] is False and result["error_code"] == "benchmark_context_unavailable"
        assert result["operation_not_started"] is True and result["inference_attempts"] == 0
        assert_unknown_context(result, context)
        assert_unknown_context(runner.history()[-1], context)
        summary = runner.get_latest_summary()
        assert summary["state"] == "failed_attempt" and summary["available"] is False
        assert_unknown_context(summary, context)
    assert [row["requested_context_tokens"] for row in runner.history()] == [65536, 131072, 262144]
    assert not runtime.mock_calls and not scheduler.mock_calls
    assert "private synthetic prompt" not in (tmp_path/"history.json").read_text()


@pytest.mark.parametrize("context", [1, 4095, 32769, 262145, 2**31-1])
def test_bounded_numeric_invalid_window_is_diagnostic_not_observed(tmp_path, context):
    runner = HardwareBenchmarkRunner(tmp_path/"history.json", runtime=object())
    result=runner.run(model="fixture", context_tokens=context)
    assert result["success"] is False and result["operation_not_started"] is True
    assert_unknown_context(result, context)
    assert_unknown_context(runner.history()[-1], context)
    assert_unknown_context(runner.get_latest_summary(), context)


@pytest.mark.parametrize("context", [None, True, False, 0, -1, 2**31, 10**120, "private input", 65536.0])
def test_invalid_or_absent_window_cannot_pollute_context_history(tmp_path, context):
    runner = HardwareBenchmarkRunner(tmp_path/"history.json", runtime=object())
    result=runner.run(model="fixture", context_tokens=context)
    assert result["success"] is False
    for payload in (result, runner.history()[-1], runner.get_latest_summary()):
        assert "requested_context_tokens" not in payload
        assert "loaded_model_context_tokens" not in payload
        assert "context_qualification_status" not in payload
    assert "private input" not in (tmp_path/"history.json").read_text()


def test_post_dispatch_failure_has_unverified_context_and_no_new_native_probe(tmp_path):
    calls=[]
    def stream(model,prompt,options):
        calls.append(options["num_ctx"])
        yield {"response": "private partial"}
        yield {"success": False, "error": "timeout", "timed_out": True}
    runtime=SimpleNamespace(generate_stream=stream, loaded_model_details=lambda **kw: pytest.fail("failed benchmark cannot query more device metadata"))
    samples=[]
    def sample():
        samples.append(True)
        return {"available": True,"dynamic_context_tokens":32768}
    runner=HardwareBenchmarkRunner(tmp_path/"history.json",runtime=runtime,vram_balancer=SimpleNamespace(sample_vram=sample))
    result=runner.run(model="fixture",prompt="private prompt",context_tokens=32768)
    assert result["success"] is False and result["outcome_unknown"] is True
    assert calls == [32768]
    for payload in (result,runner.history()[-1],runner.get_latest_summary()): assert_unknown_context(payload,32768)
    assert "private partial" not in (tmp_path/"history.json").read_text()


def test_legacy_or_forged_failed_summary_never_claims_observed_context(tmp_path):
    runner=HardwareBenchmarkRunner(tmp_path/"history.json",runtime=object())
    base={"record_type":"hardware_attempt","success":False,"model":"fixture","timestamp":1,
          "loaded_model_context_tokens":262144,"context_qualified":True,"context_qualification_status":"verified"}
    runner._persist_record(base)
    summary=runner.get_latest_summary()
    assert "requested_context_tokens" not in summary and "loaded_model_context_tokens" not in summary
    runner._persist_record({**base,"requested_context_tokens":131072})
    assert_unknown_context(runner.get_latest_summary(),131072)


@pytest.mark.parametrize("adapter", ["generic_mcp", "opencode"])
def test_actual_sdk_failed_benchmark_retains_requested_context(adapter, tmp_path, monkeypatch):
    import asyncio
    from local_ai_hub import mcp_server as server
    from local_ai_hub.client_adapters.registry import ClientRegistry
    from local_ai_hub.config import load_config
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operational_mode import set_operational_mode
    cfg_path=tmp_path/"config.toml"
    cfg_path.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(tmp_path/"state"))
        +'\n[hardware]\nprofile="high"\nauto_tune=false\n[features]\ntasks=true\nlocal_models=true\n'
        +'[models]\nprimary="fixture"\ngeneral="fixture"\n[ollama]\nenabled=true\n[telemetry]\nmode="full"\n',encoding="utf-8")
    cfg=load_config(cfg_path,probe_hardware=False,include_capability_evidence=False)
    set_operational_mode(cfg["server"]["state_dir"],"active")
    features=FeatureSet(cfg)
    monkeypatch.setattr(server,"CFG",cfg)
    monkeypatch.setattr(server,"_STATIC_SURFACE_ATTEMPTED",True)
    monkeypatch.setattr(server._ACCOUNTING_REPORTER,"record",lambda _event: None)
    old_features,old_adapter=server.FEATURES,server._client_adapter
    monkeypatch.setattr(server,"FEATURES",old_features)
    monkeypatch.setattr(server,"_client_adapter",ClientRegistry.get(client_id=adapter))
    runtime,scheduler=Mock(),Mock()
    runner=HardwareBenchmarkRunner(tmp_path/"history.json",runtime=runtime,scheduler=scheduler)
    posted=[]
    def post(path,payload,**_kwargs):
        assert path=="/api/benchmark/run"
        posted.append(payload["context_tokens"])
        return runner.run(**payload)
    monkeypatch.setattr(server.CLIENT,"post",post)
    try:
        server._reconcile_feature_catalog(features)
        for context in (65536,131072,262144):
            args={"action":"hardware_benchmark","model":"fixture","prompt":"Synthetic","max_tokens":3,"context_tokens":context}
            text,out=asyncio.run(server.mcp.call_tool("local_ai_task",args))
            assert len(text)==1 and json.loads(text[0].text)==out
            assert out["success"] is False and out["operation_not_started"] is True
            assert_unknown_context(out,context)
        assert posted==[65536,131072,262144]
        assert not runtime.mock_calls and not scheduler.mock_calls
    finally:
        server._client_adapter=old_adapter
        server._reconcile_feature_catalog(old_features)
