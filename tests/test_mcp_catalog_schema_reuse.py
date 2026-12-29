"""Actual isolated FastMCP catalog reuse and authority controls."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


_DRIVER = r"""
import asyncio
import copy
import json
import os
from pathlib import Path
from unittest.mock import patch

from mcp import types
from local_ai_hub import mcp_server as m
from local_ai_hub.client_adapters.registry import ClientRegistry
from local_ai_hub.features import FeatureSet
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.static_capability_surface import build_static_capability_surface

m._STATIC_SURFACE_ATTEMPTED = True

async def main():
    request = types.ListToolsRequest(params={})
    handler = m.mcp._mcp_server.request_handlers[types.ListToolsRequest]
    calls = []
    original = m._live_input_schema

    def counted(name, features):
        calls.append(name)
        return original(name, features)

    async def listing():
        reply = await handler(request)
        return reply.model_dump_json(by_alias=True, exclude_none=True)

    def actions(packed, tool_name):
        data = json.loads(packed)
        return next(t["inputSchema"]["properties"]["action"]["enum"]
                    for t in data["tools"] if t["name"] == tool_name)

    async def unchanged(expected):
        calls.clear()
        assert await listing() == expected
        assert calls == [], calls

    async def changed():
        calls.clear()
        result = await listing()
        assert calls, "a different catalog must be reconciled"
        return result

    with patch.object(m, "_live_input_schema", counted), patch.object(
            m.CLIENT._client, "read_static_capability_surface",
            side_effect=AssertionError("unchanged catalog must not reconnect")):
        initial = await listing()
        assert len(json.loads(initial)["tools"]) == 7
        assert "batch_replace" in actions(initial, "local_ai_repo")
        assert "reason" in actions(initial, "local_ai_task")
        scenario = os.environ["CATALOG_SCENARIO"]
        if scenario == "unchanged":
            for _ in range(4):
                await unchanged(initial)
        elif scenario == "mutations":
            tool = m._ALL_REGISTERED_TOOLS["local_ai_repo"]
            manager = m.mcp._tool_manager._tools
            # A mutable registered schema cannot mutate its detached expected receipt.
            tool.parameters["properties"]["action"]["enum"].append("not_a_registered_operation")
            assert await changed() == initial
            manager.pop("local_ai_repo")
            repaired = await changed()
            # FastMCP's existing re-insertion order can change after removing a
            # member. Compare the exact per-tool DTOs, then use that wire order
            # for all subsequent unchanged-list byte comparisons.
            by_name = lambda packed: {t["name"]: t for t in json.loads(packed)["tools"]}
            assert by_name(repaired) == by_name(initial)
            initial = repaired
            assert manager["local_ai_repo"] is tool
            manager["local_ai_repo"] = copy.copy(tool)
            assert manager["local_ai_repo"] is not tool
            assert await changed() == initial
            assert manager["local_ai_repo"] is tool

            original_batch = m.CFG.get("features", {}).get("batch_replacement")
            m.CFG["features"]["batch_replacement"] = False
            restricted = await changed()
            assert "batch_replace" not in actions(restricted, "local_ai_repo")
            if original_batch is None:
                m.CFG["features"].pop("batch_replacement")
            else:
                m.CFG["features"]["batch_replacement"] = original_batch
            assert await changed() == initial

            # A current compact/full capability change must rebuild the schema.
            adapter = m._client_adapter
            alternate = "opencode" if adapter.client_id == "codex" else "codex"
            m._client_adapter = ClientRegistry.get(client_id=alternate)
            assert await changed() != initial
            m._client_adapter = adapter
            assert await changed() == initial
            await unchanged(initial)
        else:
            assert scenario == "authority"
            state = Path(m.CFG["server"]["state_dir"])
            for mode in ("gaming", "active", "preprocessing", "active"):
                set_operational_mode(state, mode)
                await unchanged(initial)

            # Preserve one required reconciliation for changed evidence generation,
            # even if the historical evidence does not narrow configured actions.
            manifest = copy.deepcopy(m.CFG.get("_assist_manifest", {}))
            m.CFG["_assist_manifest"] = {**manifest, "generation_id": "fixture-generation"}
            assert await changed() == initial
            await unchanged(initial)
            m.CFG["_assist_manifest"] = manifest
            assert await changed() == initial

            # Same raw configuration but a narrower observed host capability.
            server = copy.deepcopy(m.CFG)
            server["_hardware"] = {"profile": "high", "platform": "win32", "os": "windows",
                "arch": "AMD64", "ram": {"total_gb": 32, "available_gb": 10},
                "gpus": [{"vendor": "nvidia", "integrated": False, "name": "fixture",
                          "vram_mb": 4096}], "openvino_devices": [], "npus": []}
            code, receipt = build_static_capability_surface(server)
            assert code == 200 and receipt["text_capability_profile"] == "low"
            assert m._adopt_static_surface(receipt)
            narrow = await listing()
            assert "reason" in actions(narrow, "local_ai_task")
            assert actions(narrow, "local_ai_task") == receipt["tool_actions"]["local_ai_task"]
            assert actions(narrow, "local_ai_work") == receipt["tool_actions"]["local_ai_work"]
            assert set(actions(narrow, "local_ai_work")) == {"status", "wait", "get", "cancel"}
            assert {"submit", "continue"} <= set(actions(initial, "local_ai_work"))
            await unchanged(narrow)
            m.CFG["_static_capability_config_revision"] = "b" * 64
            restored = await changed()
            assert m._STATIC_SURFACE_RECEIPT is None
            assert "reason" in actions(restored, "local_ai_task")
            assert actions(restored, "local_ai_work") == actions(initial, "local_ai_work")
            await unchanged(restored)
    print("catalog witness passed")

asyncio.run(main())
"""


@pytest.mark.parametrize("agent", ["codex", "opencode"])
@pytest.mark.parametrize("scenario", ["unchanged", "mutations", "authority"])
def test_actual_mcp_catalog_reuses_only_identical_authoritative_schema(tmp_path, agent, scenario):
    home = tmp_path / "home"
    home.mkdir()
    config = tmp_path / "catalog.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version=1\n"
        "[hardware]\nprofile=\"high\"\nauto_tune=false\n"
        "[server]\nstate_dir=" + json.dumps(str(tmp_path / "state")) + "\nport=41997\n"
        "[models]\nprimary=\"fixture-text\"\n[ollama]\nenabled=true\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env.pop("LOCAL_AI_TENANT", None)
    root = Path(__file__).resolve().parents[1]
    if (root / "src").is_dir():
        env["PYTHONPATH"] = os.pathsep.join(value for value in (str(root / "src"), env.get("PYTHONPATH")) if value)
    env.update(LOCAL_AI_CONFIG=str(config), LOCAL_AI_AGENT=agent, HOME=str(home), USERPROFILE=str(home),
               CATALOG_SCENARIO=scenario, PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run([sys.executable, "-B", "-c", _DRIVER], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr[-4000:]
    assert "catalog witness passed" in result.stdout
