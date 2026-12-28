import asyncio
import json
import threading

from local_ai_hub import http_server, mcp_server
from local_ai_hub.app import LocalAIApp
from local_ai_hub.client import HubClient
from local_ai_hub.features import FeatureSet


def test_evaluation_and_prompt_rendering_over_real_mcp_http(tmp_path, monkeypatch, mcp_diagnostics_enabled):
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    config = tmp_path / "hub.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n'
        '[server]\nbind="127.0.0.1"\n'
        f'port={server.server_address[1]}\n'
        f'state_dir={json.dumps(str(tmp_path / "state"))}\n'
        'auto_start_ollama=false\n'
        '[ollama]\nenabled=false\n'
        '[smart_ollama]\nenabled=false\n'
        '[observability]\nenabled=true\nflush_interval_seconds=0.01\n'
        '[telemetry]\nmode="full"\n'
        '[background_gpu]\nenabled=false\n'
        '[preprocessing]\nenabled=false\n'
        '[code_intelligence]\nenabled=false\nserena_enabled=false\n'
        '[prewarm]\nenabled=false\n'
        '[setup]\ninstall_optional_tools=false\n'
        '[models]\nallow_hf_downloads=false\n',
        encoding="utf-8",
    )
    app = None
    thread = None
    client = None
    try:
        app = LocalAIApp(str(config))
        monkeypatch.setattr(http_server, "APP", app)
        monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({
            "ollama": {"enabled": True}, "models": {"general": "fixture-text"},
        }))
        monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", None)
        monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)
        client = HubClient(auto_start=False)
        client._http_port = server.server_address[1]
        client.base_url = f"http://127.0.0.1:{client._http_port}"
        monkeypatch.setattr(mcp_server, "CLIENT", client)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        _, rendered = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "prompt_eval", "prompt": "Hello {name}", "candidate_data": {"name": "Ada"},
        }))
        assert rendered["success"] is True, rendered
        assert rendered["rendered_prompt"] == "Hello Ada", rendered
        for cohort, duration in (("hub_on", 8), ("hub_off", 12)):
            _, recorded = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
                "action": "evaluation_record", "evaluation_task_id": "fixture-case",
                "evaluation_cohort": cohort, "quality_pass": True, "test_pass": True,
                "evaluation_duration_ms": duration,
            }))
            assert recorded["success"] is True, recorded
        assert app.telemetry.flush(5)
        _, reported = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "evaluation_report", "evaluation_days": 1,
        }))
        assert reported["success"] is True, reported
        assert reported["evaluation"]["matched_tasks"] == 1, reported
        assert reported["evaluation"]["cohorts"]["hub_on"]["avg_duration_ms"] == 8
        _, routed = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "route", "task": "explain this function", "context": "def add(a, b): return a + b",
        }))
        assert routed["success"] is True, routed
        assert routed["evidence"][0]["path"] == "input" and "def add" in routed["context"], routed
        _, missing = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "result", "job_id": "job-fixture-missing",
        }))
        assert missing["success"] is False and missing["terminal"] is True, missing
        _, status = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", {"detail": "brief"}))
        assert status["success"] is True and status["version"], status
    finally:
        if client is not None:
            client.close()
        if thread is not None:
            server.shutdown()
            thread.join(timeout=3)
        server.server_close()
        if app is not None:
            app.close()
