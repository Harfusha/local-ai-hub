import asyncio

from tests.test_http_route_operation_acceptance import running_http_hub as running_http_hub
from unittest.mock import patch

from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_actions


def test_existing_jobs_remain_manageable_when_submissions_are_disabled(mcp_diagnostics_enabled):
    from local_ai_hub import mcp_server

    features = FeatureSet({'features': {'tasks': True}, 'async_jobs': {'enabled': False}})
    actions = operation_actions('local_ai_task', features)
    assert 'submit' not in actions
    assert {'status', 'wait', 'result', 'cancel'} <= set(actions)

    with (
        patch.object(mcp_server, 'FEATURES', features),
        patch.object(mcp_server, 'MCP_CFG', {'quick_timeout_seconds': 180, 'job_control_timeout_seconds': 7}),
        patch.object(mcp_server.CLIENT, 'post', return_value={'success': True}) as post,
    ):
        for action in ('status', 'wait', 'result', 'cancel'):
            arguments = {'action': action, 'job_id': 'job-fixture'}
            if action == 'wait':
                arguments['timeout_seconds'] = 0
            response = asyncio.run(mcp_server.mcp.call_tool('local_ai_task', arguments))
            assert response[1]['success'], response[1].get('error')
        calls = [call for call in post.call_args_list if call.args[0] == '/api/async-jobs']
        assert [call.args[1]['action'] for call in calls] == ['status', 'wait', 'result', 'cancel']
        assert calls[1].args[1]['timeout_seconds'] == 0
        assert [call.kwargs['timeout'] for call in calls] == [7, 7, 7, 7]


def test_sdk_job_control_uses_bounded_default_and_honors_override():
    from local_ai_hub.client import HubClient

    client = HubClient.__new__(HubClient)
    with patch.object(client, 'post', return_value={'success': True}) as post:
        client.submit_async_job('reason', {'task': 'fixture'})
        client.async_job_status('job-1')
        client.async_job_result('job-1')
        client.cancel_async_job('job-1')
        client.cancel_async_job('job-1', timeout=30)
    assert [call.kwargs['timeout'] for call in post.call_args_list] == [30, 15, 15, 15, 30]


def test_mcp_submit_uses_admission_budget(mcp_diagnostics_enabled):
    from local_ai_hub import mcp_server

    features = FeatureSet({'features': {'tasks': True}, 'async_jobs': {'enabled': True},
                           'models': {'fast_code': 'fixture-model'}})
    with (
        patch.object(mcp_server, 'FEATURES', features),
        patch.object(mcp_server, 'MCP_CFG', {'quick_timeout_seconds': 180, 'job_submit_timeout_seconds': 9}),
        patch.object(mcp_server.CLIENT, 'post', return_value={'success': True, 'job_id': 'job-fixture'}) as post,
    ):
        response = asyncio.run(mcp_server.mcp.call_tool('local_ai_task', {
            'action': 'submit', 'job_action': 'reason', 'task': 'Summarize the fixture.',
        }))
    assert response[1]['success'], response[1].get('error')
    calls = [call for call in post.call_args_list if call.args[0] == '/api/async-jobs']
    assert len(calls) == 1 and calls[0].kwargs['timeout'] == 9


def test_mcp_async_lifecycle_over_real_http(running_http_hub, monkeypatch, mcp_diagnostics_enabled):
    from urllib.parse import urlsplit

    from local_ai_hub import mcp_server
    from local_ai_hub.client import HubClient

    base_url, app = running_http_hub
    manager = app.async_jobs
    # Do not depend on host auto-tuning. Prove the disabled capability, then
    # configure the same synthetic route at both admission boundaries.
    configs = (app.config,) if manager.config is app.config else (app.config, manager.config)
    for config in configs:
        task_features = {**config.get("features", {}), "tasks": True}
        monkeypatch.setitem(config, "features", {**task_features, "local_models": False})
        assert not FeatureSet(config).async_job_action_enabled("reason")
        monkeypatch.setitem(config, "features", {**task_features, "local_models": True})
        monkeypatch.setitem(config, "models", {"fast_code": "fixture-model"})
        monkeypatch.setitem(config, "async_jobs", {**config.get("async_jobs", {}), "enabled": True})
        assert FeatureSet(config).operation_enabled("local_ai_task", "submit")
        assert FeatureSet(config).async_job_action_enabled("reason")
    monkeypatch.setattr(manager, "enabled", True)
    dispatched = []
    monkeypatch.setattr(manager, "_dispatch_background", dispatched.append)
    features = FeatureSet({"features": {"tasks": True}, "async_jobs": {"enabled": True},
                           "models": {"fast_code": "fixture-model"}})
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    client = HubClient(auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    monkeypatch.setattr(mcp_server, "CLIENT", client)

    def call(arguments):
        return asyncio.run(mcp_server.mcp.call_tool("local_ai_task", arguments))[1]

    submitted = call({"action": "submit", "job_action": "reason", "task": "Fixture problem"})
    assert submitted["success"], submitted
    job_id = submitted["job_id"]
    assert dispatched == [job_id]
    assert manager._row(job_id)["state"] == "queued"
    monkeypatch.setattr(manager, "enabled", False)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({
        "features": {"tasks": True}, "async_jobs": {"enabled": False},
    }))
    for action in ("status", "wait", "cancel", "result"):
        arguments = {"action": action, "job_id": job_id}
        if action == "wait":
            arguments["timeout_seconds"] = 0
        result = call(arguments)
        assert result.get("job_id") == job_id, (action, result)
    assert manager._row(job_id)["state"] == "cancelled"
