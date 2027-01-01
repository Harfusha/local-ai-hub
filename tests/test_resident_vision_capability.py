"""Read-only capability negotiation, not a loaded model claim."""
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from local_ai_hub import http_server
from local_ai_hub.http_admin import HTTPAdminMixin
from local_ai_hub import resident_model_projection


class Runtime:
    def __init__(self, qualified):
        self.qualified = qualified
        self.loaded_model_inventory = Mock(side_effect=AssertionError('capability must not poll inventory'))
        self.prepare_model = Mock(side_effect=AssertionError('capability must never prepare'))
    def managed_vision_candidate(self, model):
        raise AssertionError('capability need not repeat candidate metadata')
    def _managed_vision_identity(self, model, *, require_explicit_load=False):
        assert model == 'fixture-vision' and require_explicit_load is False
        return (1, 2, 'synthetic') if self.qualified else None


def app(qualified=True, vision_enabled=True):
    model = 'fixture-vision'
    route = {'url': 'http://127.0.0.1:12438', 'served_model': model, 'context_length': 8192,
        'model_filename': 'q.gguf', 'model_sha256': 'a'*64, 'mmproj_filename': 'p.gguf', 'mmproj_sha256': 'b'*64}
    config = {'models': {'vision': model}, 'ollama': {'enabled': False}, 'features': {'vision': vision_enabled},
        'llama_cpp': {'mode': 'on', 'backend': 'cuda', 'managed_model_logicals': [model],
                      'models': {model: route}, 'lazy_load_models': True, 'allow_cpu_fallback': False,
                      'fallback_to_ollama': False, 'explicit_model_loads': True}}
    return SimpleNamespace(config=config, runtime=Runtime(qualified), scheduler=SimpleNamespace(submit_resident_vision=lambda *_: None))


@pytest.mark.parametrize('qualified,enabled,expected', [(True, True, True), (False, True, False), (True, False, False)])
def test_vision_capability_only_never_claims_loaded_or_polls(qualified, enabled, expected):
    instance = app(qualified, enabled)
    project = getattr(resident_model_projection, 'resident_vision_route', None)
    assert callable(project), 'vision negotiation contract is missing'
    projection = project(instance)['role_projection']
    assert projection['version'] == 1 and projection['role'] == 'vision'
    assert projection['resident_only_dispatch'] is True and projection['managed_generation_verified'] is expected
    assert projection['resident_model_verified'] is False and projection['eligible'] is False and projection['model'] is None
    instance.runtime.loaded_model_inventory.assert_not_called(); instance.runtime.prepare_model.assert_not_called()

def test_vision_capability_does_not_claim_load_when_explicit_loads_disabled():
    instance = app()
    instance.config['llama_cpp']['explicit_model_loads'] = False
    route = resident_model_projection.resident_vision_route(instance)['role_projection']
    assert route['managed_generation_verified'] is True
    assert route['resident_model_verified'] is False
    assert route['eligible'] is False
    instance.runtime.loaded_model_inventory.assert_not_called()
    instance.runtime.prepare_model.assert_not_called()


def test_vision_reports_disabled_feature_separately_from_missing_dispatch():
    instance = app(vision_enabled=False)
    route = resident_model_projection.resident_vision_route(instance)["role_projection"]
    assert route["reason"] == "vision_disabled"
    instance = app()
    instance.scheduler = SimpleNamespace()
    route = resident_model_projection.resident_vision_route(instance)["role_projection"]
    assert route["reason"] == "resident_dispatch_unavailable"
    assert not route["eligible"] and not route["resident_model_verified"]
    instance.runtime.loaded_model_inventory.assert_not_called()
    instance.runtime.prepare_model.assert_not_called()


def test_http_vision_capability_exact_role_does_not_change_ordinary_or_unknown(monkeypatch):
    monkeypatch.setattr(http_server, 'APP', app())
    ordinary = {'success': True, 'loaded_model_details': []}
    handler = SimpleNamespace(_send=Mock(), _resident_model_snapshot=Mock(return_value=ordinary))
    assert HTTPAdminMixin._handle_admin_get(handler, '/api/models/resident', {})
    handler._send.assert_called_once_with(200, ordinary)
    handler._send.reset_mock()
    assert HTTPAdminMixin._handle_admin_get(handler, '/api/models/resident', {'role': ['vision']})
    status, body = handler._send.call_args.args
    assert status == 200 and body['role_projection']['managed_generation_verified'] is True
    handler._send.reset_mock()
    assert HTTPAdminMixin._handle_admin_get(handler, '/api/models/resident', {'role': ['other']})
    handler._send.assert_called_once_with(400, {'success': False, 'error_code': 'unsupported_resident_role'})
    assert handler._resident_model_snapshot.call_count == 1
