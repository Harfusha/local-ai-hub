"""Concurrent real stdio list handler bootstrap, no tool or model dispatch."""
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
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, PropertyMock

from mcp import types
from local_ai_hub import mcp_server as m
from local_ai_hub.config import load_config
from local_ai_hub.static_capability_surface import build_static_capability_surface

assert m.CFG["_hardware"]["inventory_deferred"] is True
assert not m.FEATURES.tasks
profile = "high"
def inventory(_requested):
    return {"profile": profile, "platform": "win32", "os": "windows", "arch": "AMD64",
            "ram": {"total_gb": 32, "available_gb": 12}, "gpus": [
                {"vendor": "nvidia", "integrated": False, "name": "fixture",
                 "vram_mb": 16384}],
            "openvino_devices": [], "npus": [], "basalt": {"compatible": False}}

with patch("local_ai_hub.hardware.detect_hardware", inventory):
    actual = load_config(os.environ["LOCAL_AI_CONFIG"], include_capability_evidence=False)
code, receipt = build_static_capability_surface(actual)
assert code == 200 and receipt["feature_flags"]["complex_text_enabled"]
assert receipt["config_revision"] == m.CFG["_static_capability_config_revision"]
scenario = os.environ["BOOTSTRAP_SCENARIO"]
if scenario == "invalid":
    receipt = {**receipt, "registry_revision": "a" * 64}

started, release, completed = (threading.Event() for _ in range(3))
reader_calls = []
notifications = []

def reader():
    reader_calls.append("passive")
    started.set()
    try:
        assert release.wait(5.0)
        return copy.deepcopy(receipt)
    finally:
        completed.set()

async def notify():
    notifications.append("changed")

async def main():
    request = types.ListToolsRequest(params={})
    server = m.mcp._mcp_server
    handler = server.request_handlers[types.ListToolsRequest]
    session = SimpleNamespace(send_tool_list_changed=notify)
    second_started = asyncio.Event()
    first = second = None

    async def listing(second_call=False):
        if second_call:
            second_started.set()
        result = await handler(request)
        return result.model_dump_json(by_alias=True, exclude_none=True)

    def supports_reason(packed):
        tools = json.loads(packed)["tools"]
        task = next(t for t in tools if t["name"] == "local_ai_task")
        return "reason" in task["inputSchema"]["properties"]["action"]["enum"]

    with patch.object(m.CLIENT._client, "read_static_capability_surface", reader), patch.object(
            type(server), "request_context", new_callable=PropertyMock,
            return_value=SimpleNamespace(session=session)):
        first = asyncio.create_task(listing())
        try:
            assert await asyncio.to_thread(started.wait, 2.0)
            if scenario != "late_waiter":
                second = asyncio.create_task(listing(True))
                await asyncio.wait_for(second_started.wait(), 2.0)

            if scenario in {"cancel_first", "late_waiter"}:
                first.cancel()
                try:
                    await first
                except asyncio.CancelledError:
                    pass
                else:
                    raise AssertionError("request cancellation was swallowed")

            if scenario == "stale":
                m.CFG["_static_capability_config_revision"] = "b" * 64
            if scenario == "shared":
                m.prepare_shared_http_transport()
            release.set()
            assert await asyncio.to_thread(completed.wait, 2.0)
            if second is None:
                second = asyncio.create_task(listing(True))
            second_result = await asyncio.wait_for(second, 5.0)
            results = [second_result]
            if not first.cancelled():
                results.append(await asyncio.wait_for(first, 5.0))
            results.append(await listing())
            expected = scenario in {"valid", "cancel_first", "late_waiter"}
            assert all(supports_reason(item) is expected for item in results), [
                supports_reason(item) for item in results]
            assert len(set(results)) == 1
            assert reader_calls == ["passive"]
            assert notifications == (["changed"] if expected else [])
            assert (m._STATIC_SURFACE_RECEIPT is not None) is expected
        finally:
            release.set()
            for task in (first, second):
                if task is not None and not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
    print("static bootstrap witness passed")

asyncio.run(main())
"""


@pytest.mark.parametrize("scenario", ["valid", "cancel_first", "late_waiter", "invalid", "stale", "shared"])
def test_concurrent_first_list_uses_one_authoritative_static_receipt(tmp_path, scenario):
    home = tmp_path / "home"
    home.mkdir()
    config = tmp_path / "catalog.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version=1\n"
        "[hardware]\nprofile=\"high\"\nauto_tune=true\n"
        "[server]\nstate_dir=" + json.dumps(str(tmp_path / "state")) + "\nport=41997\n"
        "[ollama]\nenabled=true\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env.pop("LOCAL_AI_TENANT", None)
    root = Path(__file__).resolve().parents[1]
    if (root / "src").is_dir():
        env["PYTHONPATH"] = os.pathsep.join(value for value in (str(root / "src"), env.get("PYTHONPATH")) if value)
    env.update(LOCAL_AI_CONFIG=str(config), LOCAL_AI_AGENT="generic_mcp" if scenario == "shared" else "codex",
               HOME=str(home), USERPROFILE=str(home), BOOTSTRAP_SCENARIO=scenario, PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run([sys.executable, "-B", "-c", _DRIVER], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr[-4000:]
    assert "static bootstrap witness passed" in result.stdout
