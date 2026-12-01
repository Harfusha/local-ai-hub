from __future__ import annotations

import importlib.util
import json
import os
import sys
import tomllib
from pathlib import Path

import pytest
from local_ai_hub.config import load_config
from local_ai_hub.generator import generate_mcp_configs
from mcp_stdio_catalog_support import stdio_catalog

ROOT = Path(__file__).resolve().parents[1]
SETUP_SPEC = importlib.util.spec_from_file_location("local_ai_hub_setup", ROOT / "tools" / "setup.py")
assert SETUP_SPEC and SETUP_SPEC.loader
setup = importlib.util.module_from_spec(SETUP_SPEC)
SETUP_SPEC.loader.exec_module(setup)
EXPECTED_TOOLS = {
    "local_ai_artifact",
    "local_ai_coord",
    "local_ai_rag",
    "local_ai_repo",
    "local_ai_status",
    "local_ai_task",
    "local_ai_work",
}


def _handshake(manifest_entry: dict[str, object]) -> None:
    env = os.environ.copy()
    env.update(manifest_entry.get("env", {}))
    initialized, catalog = stdio_catalog(
        [manifest_entry["command"], *manifest_entry["args"]],
        env=env, cwd=Path(manifest_entry["cwd"]), timeout=20,
        initialize_params={
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "manifest-test", "version": "1"},
        },
    )
    assert initialized["serverInfo"]["name"] == "Local AI Hub (compact)"
    names = [tool["name"] for tool in catalog["tools"]]
    assert set(names) == EXPECTED_TOOLS
    assert len(names) == len(EXPECTED_TOOLS)


@pytest.mark.parametrize(
    "agent",
    ["generic", "claude", "gemini", "cursor", "windsurf", "copilot", "codex", "antigravity"],
)
def test_generated_stdio_manifest_performs_initialize_and_complete_tools_list(tmp_path: Path, agent: str):
    config = tmp_path / "config.toml"
    state_dir = json.dumps(str(tmp_path / "state" / agent))
    config.write_text(
        "[local_ai_hub]\n"
        "config_schema_version = 1\n\n"
        "[server]\n"
        f"state_dir = {state_dir}\n"
        "port = 21435\n"
        "auto_start_ollama = true\n\n"
        '[hardware]\nprofile = "high"\n'
        "[ollama]\n"
        "enabled = true\n",
        encoding="utf-8",
    )
    cfg = load_config(str(config))
    entry = generate_mcp_configs(cfg, tmp_path, Path(sys.executable), agent=agent)["local-ai"]
    assert entry["env"]["LOCAL_AI_AGENT"] == agent
    assert entry["env"]["LOCAL_AI_AGENT_PROFILE"] == agent
    entry["env"]["PYTHONPATH"] = str(ROOT / "src")
    manifest_path = tmp_path / "mcp-servers.json"
    manifest_path.write_text(json.dumps({"mcpServers": {"local-ai": entry}}), encoding="utf-8")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_entry = manifest["mcpServers"]["local-ai"]
    _handshake(manifest_entry)


@pytest.mark.parametrize(
    "host,agent,manifest_kind",
    [
        ("claude", "claude", "json"),
        ("gemini", "gemini", "json"),
        ("cursor", "cursor", "json"),
        ("windsurf", "windsurf", "json"),
        ("copilot", "copilot", "json"),
        ("codex", "codex", "toml"),
        ("antigravity", "antigravity", "antigravity"),
    ],
)
def test_merged_host_manifest_entry_performs_initialize_and_complete_tools_list(
    tmp_path: Path, host: str, agent: str, manifest_kind: str,
):
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    config = install_dir / "config.toml"
    state_dir = json.dumps(str(tmp_path / "state"))
    config.write_text(
        "[local_ai_hub]\n"
        "config_schema_version = 1\n\n"
        "[server]\n"
        f"state_dir = {state_dir}\n"
        "port = 21435\n"
        "auto_start_ollama = true\n\n"
        '[hardware]\nprofile = "high"\n'
        "[ollama]\n"
        "enabled = true\n",
        encoding="utf-8",
    )
    servers = setup.build_mcp_entries(
        install_dir, Path(sys.executable), None, agent,
        {"code_intelligence": {"direct_agent_mcp": False}},
    )
    servers["local-ai"]["env"]["PYTHONPATH"] = str(ROOT / "src")

    if manifest_kind == "vscode":
        path = tmp_path / f"{host}.json"
        setup.vscode_mcp_merge(path, servers, False)
        manifest_entry = json.loads(path.read_text(encoding="utf-8"))["servers"]["local-ai"]
        assert manifest_entry["type"] == "stdio"
    elif manifest_kind == "toml":
        path = tmp_path / f"{host}.toml"
        setup.codex_mcp_merge(path, servers, False)
        manifest_entry = tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"]["local-ai"]
    elif manifest_kind == "antigravity":
        path = tmp_path / f"{host}.json"
        setup.sync_antigravity_mcp_config(path, install_dir, Path(sys.executable), None,
                                          {"code_intelligence": {"direct_agent_mcp": False}}, False)
        manifest_entry = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["local-ai"]
        manifest_entry["env"]["PYTHONPATH"] = str(ROOT / "src")
    else:
        path = tmp_path / f"{host}.json"
        setup.json_mcp_merge(path, servers, False)
        manifest_entry = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["local-ai"]

    assert manifest_entry["command"] == str(sys.executable)
    assert manifest_entry["args"] == ["-m", "local_ai_hub.mcp_server"]
    assert manifest_entry["cwd"] == str(install_dir)
    assert manifest_entry["env"]["LOCAL_AI_CONFIG"] == str(config)
    assert manifest_entry["env"]["PYTHONPATH"] == str(ROOT / "src")
    assert manifest_entry["env"]["LOCAL_AI_AGENT"] == agent
    assert manifest_entry["env"]["LOCAL_AI_AGENT_PROFILE"] == agent
    _handshake(manifest_entry)


def test_gemini_cli_mcp_entries_omit_unsupported_server_options(tmp_path: Path):
    config_path = tmp_path / "config.toml"
    config_path.write_text("[local_ai_hub]\nconfig_schema_version = 1\n", encoding="utf-8")
    cfg = load_config(str(config_path))
    generated = generate_mcp_configs(cfg, ROOT, Path(sys.executable), agent="gemini")
    installed = setup.build_mcp_entries(ROOT, Path(sys.executable), None, "gemini", cfg)

    for entry in (generated["local-ai"], installed["local-ai"]):
        assert "force_all_tools_eager" not in entry
        assert "skip_tool_name_prefix" not in entry
