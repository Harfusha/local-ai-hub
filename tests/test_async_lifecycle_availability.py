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
        patch.object(mcp_server.CLIENT, 'post', return_value={'success': True}) as post,
    ):
        for action in ('status', 'wait', 'result', 'cancel'):
            arguments = {'action': action, 'job_id': 'job-fixture'}
            if action == 'wait':
                arguments['timeout_seconds'] = 0
            response = asyncio.run(mcp_server.mcp.call_tool('local_ai_task', arguments))
            assert response[1]['success']
        calls = [call for call in post.call_args_list if call.args[0] == '/api/async-jobs']
        assert [call.args[1]['action'] for call in calls] == ['status', 'wait', 'result', 'cancel']
        assert calls[1].args[1]['timeout_seconds'] == 0
