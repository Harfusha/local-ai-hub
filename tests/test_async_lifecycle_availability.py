import asyncio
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
