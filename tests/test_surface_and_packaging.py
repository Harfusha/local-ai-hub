from __future__ import annotations

import ast
import tomllib
from pathlib import Path

from local_ai_hub import __version__
from local_ai_hub.config import load_config
from local_ai_hub.http_server import _is_client_disconnect

ROOT = Path(__file__).resolve().parents[1]


def test_compact_mcp_surface_is_exactly_seven_tools():
    source = (ROOT / "src" / "local_ai_hub" / "mcp_server.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    tools = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for deco in node.decorator_list:
                if isinstance(deco, ast.Call) and isinstance(deco.func, ast.Attribute) and deco.func.attr == "tool":
                    tools.append(node.name)
        elif isinstance(node, ast.Assign):
            target = node.targets[0].id if node.targets and isinstance(node.targets[0], ast.Name) else ""
            if "mcp.tool()" in ast.unparse(node.value):
                tools.append(target)
    assert len(tools) == 7
    assert set(tools) == {"local_ai_status", "local_ai_task", "local_ai_repo", "local_ai_rag", "local_ai_coord", "local_ai_artifact", "local_ai_work"}
    assert not (ROOT / "mcp" / "local_ai_mcp_full.py").exists()


def test_packaged_defaults_match_source_defaults():
    packaged = (ROOT / "defaults.toml").read_text(encoding="utf-8").replace("\r\n", "\n")
    source = (ROOT / "src" / "local_ai_hub" / "defaults.toml").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert packaged == source


def test_browser_bridge_files_are_in_source_and_wheel_manifests():
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for name in ("background.js", "capture.js", "manifest.json", "README.md"):
        assert f"browser_bridge/{name}" in manifest or "recursive-include browser_bridge" in manifest
        assert f"browser_bridge/{name}" in pyproject


def test_sdist_manifest_prunes_internal_superpowers_docs_after_docs_include():
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    docs_include = manifest.index("recursive-include docs *.md")
    internal_docs_prune = manifest.index("prune docs/superpowers")

    assert internal_docs_prune > docs_include


def test_shipping_agent_policy_advertises_compact_workflow():
    policy = " ".join((ROOT / "AGENTS.md").read_text(encoding="utf-8").split())
    assert "local-ai-orchestrator" in policy
    assert "Work only on the existing default branch (`master`)" in policy
    assert "preserve unrelated edits" in policy
    assert (
        "Routine personal development does not require a plan, receipt, manual hash pin, backup, approval, or full test run."
        in policy
    )
    assert (
        "Use plans, tasks and receipts when substantial work needs durable tracking, formal acceptance or coordination across owners and sessions; no routine solo rituals."
        in policy
    )
    assert "The active MCP `tools/list` schema is authoritative" in policy
    assert "native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded authorized native read after a positively read-only transport failure." in policy
    assert "[Git Change Intelligence](docs/GIT_CHANGE_INTELLIGENCE.md)" in policy
    assert "active hardware profile and user overrides" in policy
    assert "`docs/MODEL_CAPABILITIES.md`" in policy
    assert "check the effective backend and installed models before inference" in policy


def test_version_and_disconnect_regressions(tmp_path: Path):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert __version__ == project["project"]["version"]
    assert _is_client_disconnect(BrokenPipeError()) is True
    assert _is_client_disconnect(ConnectionResetError()) is True
    assert _is_client_disconnect(ConnectionAbortedError()) is True
    err_10038 = OSError(10038, "An operation was attempted on something that is not a socket")
    setattr(err_10038, "winerror", 10038)
    assert _is_client_disconnect(err_10038) is True
    err_10058 = OSError(10058, "Cannot send after socket shutdown")
    setattr(err_10058, "winerror", 10058)
    assert _is_client_disconnect(err_10058) is True
    assert _is_client_disconnect(OSError("WinError 10054: connection reset")) is True
    assert _is_client_disconnect(ValueError("not socket error")) is False
    p = tmp_path / "config.toml"
    p.write_text(f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nstate_dir="{(tmp_path / "state").as_posix()}"\n[hardware]\nprofile="cpu"\n', encoding="utf-8")
    cfg = load_config(str(p))
    assert Path(cfg["server"]["state_dir"]).resolve() == (tmp_path / "state").resolve()


def test_remote_bind_is_unsupported_and_remote_overrides_are_rejected():
    from local_ai_hub.http_server import validate_network_security
    import pytest
    validate_network_security({"server": {"bind": "127.0.0.1"}, "security": {}})
    for bind, security in (
        ("0.0.0.0", {"api_token": ""}),
        ("localhost", {}),
        ("::1", {}),
    ):
        with pytest.raises(RuntimeError, match="bind must be 127.0.0.1"):
            validate_network_security({"server": {"bind": bind}, "security": security})

    for config in (
        {"server": {"bind": "127.0.0.1", "client_host": "remote.example"}},
        {"server": {"bind": "127.0.0.1"}, "security": {"allow_remote": False}},
        {"server": {"bind": "127.0.0.1"}, "security": {"allowed_origins": ["https://remote.example"]}},
    ):
        with pytest.raises(RuntimeError, match="removed"):
            validate_network_security(config)

    from local_ai_hub.http_server import Handler, LocalAIHTTPServer
    for bind in ("0.0.0.0", "localhost", "::", "::1"):
        with pytest.raises(RuntimeError, match="server.bind must be 127.0.0.1"):
            LocalAIHTTPServer((bind, 0), Handler)


def test_telemetry_summary_cache_is_reachable(tmp_path: Path):
    from local_ai_hub.telemetry import TelemetryStore
    store = TelemetryStore(tmp_path / "telemetry-state", enabled=True, flush_interval_seconds=0.01)
    try:
        first = store.summary(1)
        second = store.summary(1)
        assert first["enabled"] is True
        assert second == first
        assert (1, "window", None, 10) in store._summary_cache
    finally:
        store.close()


def test_telemetry_summary_exposes_request_and_signed_token_accounting(tmp_path: Path):
    from local_ai_hub.telemetry import TelemetryStore

    store = TelemetryStore(
        tmp_path / "telemetry-state",
        enabled=True,
        cloud_input_token_cost_usd_per_million=5.0,
        cloud_output_token_cost_usd_per_million=5.0,
        flush_interval_seconds=0.01,
    )
    try:
        store.record(event_type="inference", avoided_cloud_tokens=2_000_000, success=True, duration_ms=1)
        store.record_tool_accounting({
            "tool": "local_ai_repo",
            "gross_cloud_tokens_avoided_est": 2_000_000,
            "gross_input_tokens_avoided_est": 1_250_000,
            "gross_output_tokens_avoided_est": 750_000,
            "agent_protocol_tokens_est": 250_000,
            "agent_tool_request_tokens_est": 50_000,
            "agent_tool_response_tokens_est": 200_000,
            "net_cloud_token_delta_est": 1_750_000,
            "cloud_token_overhead_est": 0,
            "net_after_schema_token_delta_est": 1_700_000,
            "schema_adjusted_overhead_est": 0,
        })
        store.record_http(action="/api/delegate", status_code=200, success=True, duration_ms=2)
        store.flush(1.0)
        summary = store.summary(1)
        assert summary["http"]["requests"] == 1
        assert summary["context_tokens_avoided_est"] == 2_000_000
        assert summary["net_cloud_token_delta_est"] == 1_750_000
        assert summary["estimated_savings_usd"] == 8.75
        assert summary["cloud_input_token_cost_usd_per_million"] == 5.0
        assert summary["cloud_output_token_cost_usd_per_million"] == 5.0
        assert "cloud_token_cost_usd_per_million" not in summary
    finally:
        store.close()

def test_repo_cache_stale_root_and_none_result_are_structured():
    from local_ai_hub.services import LocalAIServices

    class _State:
        def __init__(self, fail: bool = False):
            self.fail = fail
        def fingerprint(self, root: str):
            if self.fail:
                raise ValueError(f"root directory does not exist: {root}")
            return {"fingerprint": "abc", "kind": "git"}

    class _Flight:
        def __init__(self, value):
            self.value = value
        def get_or_compute(self, key, compute):
            return self.value, False, False

    svc = object.__new__(LocalAIServices)
    svc.preprocessor = None
    svc.repo_state = _State(fail=True)
    svc.repo_flight = _Flight(None)
    stale = svc._repo_cached("context", "/deleted/repo", {}, lambda: None)
    assert stale["success"] is False
    assert stale["stale_root"] is True
    assert stale["error_type"] == "ValueError"
    assert stale["error_code"] == "stale_repository_input"
    assert stale["status_code"] == 409
    assert stale["terminal"] is True
    assert stale["retryable"] is False

    from local_ai_hub.http_server import _api_result_http_response

    status, body = _api_result_http_response(stale)
    assert status == 409
    assert body["error_code"] == "stale_repository_input"

    svc.repo_state = _State(fail=False)
    svc.repo_flight = _Flight(None)
    empty = svc._repo_cached("context", "/repo", {}, lambda: None)
    assert empty["success"] is False
    assert empty["workspace_cache"]["operation"] == "context"


def test_hybrid_context_missing_root_is_explicitly_degraded(tmp_path: Path):
    from local_ai_hub.services import LocalAIServices
    svc = object.__new__(LocalAIServices)
    out = svc._hybrid_context(str(tmp_path / "gone"), "query", workspace=None, max_tokens=500)
    assert out["success"] is False
    assert out["stale_root"] is True
    assert out["degraded"] is True
    assert out["error_type"] == "ValueError"


def test_release_check_allow_installed(tmp_path: Path):
    from tools.release_check import _iter_release_hygiene_violations

    (tmp_path / ".venv" / "Lib").mkdir(parents=True)
    (tmp_path / ".venv" / "Lib" / "site.py").write_text("# dummy", encoding="utf-8")
    (tmp_path / "tool-envs" / "serena").mkdir(parents=True)
    (tmp_path / "tool-envs" / "serena" / "tool.py").write_text("# dummy", encoding="utf-8")
    (tmp_path / "state" / "logs").mkdir(parents=True)
    (tmp_path / "state" / "logs" / "hub.log").write_text("log", encoding="utf-8")
    (tmp_path / "config.toml").write_text("dummy", encoding="utf-8")
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated" / "mcp.json").write_text("{}", encoding="utf-8")

    violations_strict = list(_iter_release_hygiene_violations(tmp_path, post_test=True, allow_installed=False))
    assert len(violations_strict) > 0

    violations_installed = list(_iter_release_hygiene_violations(tmp_path, allow_installed=True))
    assert len(violations_installed) == 0


def test_release_check_allow_installed_ignores_config_backup(tmp_path: Path):
    from tools.release_check import _iter_release_hygiene_violations

    (tmp_path / "config.toml").write_text("dummy", encoding="utf-8")
    (tmp_path / "config.toml.local-ai-hub-backup-20260919-012113-076").write_text("backup", encoding="utf-8")

    violations = list(_iter_release_hygiene_violations(tmp_path, allow_installed=True))

    assert violations == []
