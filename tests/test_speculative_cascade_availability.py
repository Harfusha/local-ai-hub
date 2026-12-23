from local_ai_hub.services import ServiceDelegationMixin
from local_ai_hub.router import ModelRouter


def test_installed_route_can_run_explicit_cascade(tmp_path):
    class Service(ServiceDelegationMixin):
        config = {
            '_execution_manifest': {},
            'models': {'fast_code': 'final-model', 'draft_code': 'draft-model'},
        }
        router = ModelRouter(config)

        def _generate(self, model, *args, **kwargs):
            calls.append((model, kwargs))
            if model == 'draft-model':
                return {'success': True, 'text': 'candidate'}
            return {'success': False, 'error': 'synthetic stop'}

    calls = []
    result = Service().speculative_draft({'task': 'change code', 'root': str(tmp_path), 'use_cascade': True})
    assert result['success'] is False
    assert [model for model, _ in calls] == ['draft-model', 'final-model']
    assert all(options['allow_model_fallback'] is False for _, options in calls)
    assert [options['route']['model'] for _, options in calls] == ['draft-model', 'final-model']
