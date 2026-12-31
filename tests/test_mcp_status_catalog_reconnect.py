"""Actual daemon warming receipt and stdio status contract, no live I/O."""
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
import time
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import mcp_server as m, config
from local_ai_hub.app_status import AppStatusMixin
from local_ai_hub.features import FeatureSet
from local_ai_hub.mcp_tools_status import local_ai_status
from local_ai_hub.operational_mode import OperationalModeSnapshot
from local_ai_hub.static_capability_surface import apply_static_capability_surface, build_static_capability_surface
from mcp.shared.memory import create_connected_server_and_client_session

old = copy.deepcopy(m.CFG)
new = copy.deepcopy(old)
new['features']['rag'] = False
new['_static_capability_config_revision'] = config._static_capability_config_revision({'features': {'rag': False}})

def receipt(cfg):
    host = copy.deepcopy(cfg)
    host['_hardware'] = {'profile':'high', 'platform':'linux', 'os':'linux', 'arch':'x86_64',
        'ram': {'total_gb':32,'available_gb':12}, 'gpus':[{'vendor':'nvidia','integrated':False,'name':'fixture','vram_mb':16384}],
        'openvino_devices':[], 'npus':[]}
    status, surface = build_static_capability_surface(host)
    assert status == 200
    projected = apply_static_capability_surface(cfg, FeatureSet(cfg), surface)
    assert projected is not None
    return surface, projected

old_receipt, _ = receipt(old)
new_receipt, confirmed = receipt(new)
assert m._adopt_static_surface(old_receipt) or m._validated_static_surface_active()
m._STATIC_SURFACE_ATTEMPTED = True
warming = AppStatusMixin._snapshot_warming(SimpleNamespace(started_at=time.time()-1), 'process')
assert warming['success'] is True and warming['snapshot_warming'] is True and 'capabilities' not in warming
observed = [warming]
gets = []
def get(path, **kwargs):
    assert path == '/api/live/status?light=1&health_only=true'
    gets.append(path)
    return copy.deepcopy(observed[0])

def forbidden(*args, **kwargs):
    raise AssertionError('no live request/model/bootstrap')

with (patch.object(m.CLIENT, 'get', get), patch.object(m.CLIENT, 'post', forbidden),
      patch.object(m.CLIENT, 'ensure_server', forbidden),
      patch.object(m.CLIENT._client,'read_static_capability_surface',return_value=None),
      patch.object(m,'load_operational_mode',lambda *_:OperationalModeSnapshot('active',0,None)),
      patch.object(m._ACCOUNTING_REPORTER,'record',lambda *_:None)):
    # Same-revision fallback remains exactly as before.
    before = local_ai_status()
    assert before['success'] is True and before['degraded'] is True
    assert before['capabilities']['embedding_retrieval']['available'] is True
    assert 'mcp_catalog_reconnect_required' not in before
    assert m._adopt_static_surface(new_receipt, confirmed, observed_local_revision=old['_static_capability_config_revision'])
    assert 'local_ai_rag' not in m.mcp._tool_manager._tools
    assert m._catalog_reconnect_error('local_ai_rag', {'action':'search'})['status_code'] == 409
    after = local_ai_status()
    assert after['success'] is True and after['degraded'] is True and after['hub_online'] is True
    assert after['capabilities'] == {}
    assert after['mcp_catalog_reconnect_required'] is True
    assert after['mcp_capability_observation'] == 'unavailable'
    assert after['status_code'] == 200 and after['error'] == warming['error']
    assert len(gets) == 2

    # A true backend capability map still reports backend health; the
    # reconnect notice distinguishes it from this older MCP catalog.
    observed[0] = {'success': True, 'hub_online': True, 'version': warming['version'],
        'degraded': False, 'hardware_profile': 'high', 'capabilities': confirmed.capability_status()}
    current = local_ai_status()
    assert current['success'] is True and current['capabilities']['embedding_retrieval']['available'] is False
    assert any(row['available'] is True for row in current['capabilities'].values())
    assert current['mcp_catalog_reconnect_required'] is True
    assert 'mcp_capability_observation' not in current
    assert len(gets) == 3

    # Actual wire budgets and the true SDK call path keep the typed distinction.
    # The generic budget projector and its tight status-specific fallback both
    # operate on the exact same response object rather than refetching status.
    async def connected():
        async with create_connected_server_and_client_session(m.mcp) as session:
            count = len(gets)
            observed[0] = warming
            result = (await session.call_tool('local_ai_status', {'detail':'brief'})).structuredContent
            assert result['success'] is True and result['capabilities'] == {}
            assert result['mcp_catalog_reconnect_required'] is True
            assert result['mcp_capability_observation'] == 'unavailable'
            assert len(gets) == count + 1
    asyncio.run(connected())

    for original in (after, current):
        passed = []
        for tokens in (256, 384, 512, 768):
            value = m._mcp_budget_payload('local_ai_status', {'detail':'brief','max_response_tokens':tokens}, copy.deepcopy(original))
            payload = value[1] if isinstance(value, tuple) else value
            if payload.get('success') is not True:
                continue  # Existing too-small response budget remains allowed.
            assert payload['mcp_catalog_reconnect_required'] is True, payload
            if original is after:
                assert payload['mcp_capability_observation'] == 'unavailable' and payload['capabilities'] == {}, payload
            else:
                assert 'mcp_capability_observation' not in payload
            passed.append((tokens, payload.get('capabilities_truncated') is True))
        assert passed, original
        if original is current:
            assert any(truncated for _, truncated in passed), passed
    assert len(gets) == 4
    assert m._adopt_static_surface(old_receipt)
    restored = local_ai_status()
    assert restored['capabilities'] == before['capabilities']
    assert 'mcp_catalog_reconnect_required' not in restored and 'mcp_capability_observation' not in restored
    assert len(gets) == 5
print('status reconnect witness passed')
"""

@pytest.mark.parametrize("agent", ["codex", "opencode"])
def test_status_warming_never_borrows_stale_configured_capabilities(tmp_path, agent):
    home = tmp_path / "home"
    home.mkdir()
    config = tmp_path / "catalog.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n'
        '[server]\nstate_dir=' + json.dumps(str(tmp_path / "state")) + '\nport=41997\n'
        '[features]\nrag=true\nbatch_replacement=true\n[models]\nprimary="fixture-text"\n'
        '[ollama]\nenabled=true\n[telemetry]\nmode="off"\n', encoding="utf-8",
    )
    env = dict(os.environ)
    env.pop("LOCAL_AI_TENANT", None)
    root = Path(__file__).resolve().parents[1]
    if (root / "src").is_dir():
        env["PYTHONPATH"] = os.pathsep.join(value for value in (str(root / "src"), env.get("PYTHONPATH")) if value)
    env.update(LOCAL_AI_CONFIG=str(config), LOCAL_AI_AGENT=agent, HOME=str(home), USERPROFILE=str(home), PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run([sys.executable, "-B", "-c", _DRIVER], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr[-5000:]
    assert "status reconnect witness passed" in result.stdout
