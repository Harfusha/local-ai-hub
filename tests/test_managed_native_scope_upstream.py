"""A blocked mapped route cannot return a stale cache or hand off a peer."""
from collections import Counter
from types import SimpleNamespace
from unittest.mock import MagicMock
from threading import RLock

import pytest
from local_ai_hub.services import LocalAIServices
from local_ai_hub.tiered_ollama import TieredOllamaRuntime
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from test_managed_native_scope_conflict import MINI, VISION, ORDINARY, REASON, DIGEST, config, runtime
from test_generation_execution_policy import MODEL, PROMPT, SYSTEM, ROUTE, _service, _generate


def selected_cfg(tmp_path, model):
    cfg = config(tmp_path)['llama_cpp']
    cfg['models'][model] = dict(cfg['models'][MINI])
    return cfg


def test_exact_generation_cache_cannot_return_old_ordinary_result(tmp_path):
    service, backend, scheduler = _service(tmp_path)
    assert _generate(service)['success'] and _generate(service)['cache_hit']
    assert len(backend.calls) == len(scheduler.calls) == 1
    service.config['llama_cpp'] = selected_cfg(tmp_path, MODEL)
    result = _generate(service)
    assert result['error_code'] == REASON and result['request_not_sent'] and result['terminal']
    assert len(backend.calls) == len(scheduler.calls) == 1
    assert result['_cacheable'] is False
    service.config['llama_cpp']['models'].pop(MODEL)
    assert _generate(service)['cache_hit'] and len(backend.calls) == 1


def test_semantic_generation_lookup_blocked_before_any_cache_access(tmp_path):
    service, backend, scheduler = _service(tmp_path)
    service.config['llama_cpp'] = selected_cfg(tmp_path, MODEL)
    generation = service.generation_cache
    service.generation_cache = MagicMock(wraps=generation)
    service.semantic_cache = MagicMock(wraps=service.semantic_cache)
    result = service._generate(MODEL, 'Choose current known evidence.', '', 64, 0.0,
                               priority=5, source='delegate:worker', semantic_query='Choose current known evidence.')
    assert result['error_code'] == REASON
    assert not service.generation_cache.mock_calls and not service.semantic_cache.mock_calls
    assert not backend.calls and not scheduler.calls


def test_authorized_fallback_skips_excluded_mapping_without_consuming_candidate_slot(tmp_path):
    service, backend, scheduler = _service(tmp_path)
    service.config['llama_cpp'] = selected_cfg(tmp_path, MINI)
    service.config['resilience'].update(model_fallbacks={MODEL: [MINI, ORDINARY]}, max_model_fallbacks=1)
    service.config['models']['general'] = ORDINARY
    from local_ai_hub.model_policy import ModelExecutionPolicy
    service.model_policy = ModelExecutionPolicy(service.config)
    backend.behavior = lambda **_: {'error': 'connection refused'} if len(backend.calls) == 1 else backend.completed()
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {"max_model_calls": 2, "max_model_switches": 1, "max_retries": 1}})
    with execution_budget_scope(budget):
        result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, priority=5, source='delegate:worker',
                                   use_cache=False, route={**ROUTE, "model_override": False, "model": MODEL})
    assert result['success'] and result['model'] == ORDINARY and result['fallback_used'], result
    assert [call['payload']['model'] for call in backend.calls] == [MODEL, ORDINARY]
    assert [call['model'] for call in scheduler.calls] == [MODEL, ORDINARY]


def proxy(tmp_path):
    service = object.__new__(LocalAIServices)
    service.config = {'ollama': {'enabled': True}, 'models': {'general': MINI}}
    service._proxy_timeout_seconds = lambda *_: 30
    service._battery_context_budget_factor = lambda: 1.0
    service._available_vram_mb = lambda: None
    service.model_policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kw: (payload, None))
    counts = Counter(); exact = {}
    def request(*_args, **_kwargs):
        counts['request'] += 1
        return {'response': 'result', 'done': True}
    def digest(*_args, **_kwargs):
        counts['digest'] += 1
        return DIGEST
    def verify(_endpoint, payload):
        counts['verify'] += 1
        return dict(payload), None
    def compute(key, run, **_kw):
        counts['cache'] += 1
        if key in exact:
            return dict(exact[key]), True, False
        result = run(); exact[key] = dict(result)
        return result, False, False
    service.scheduler = SimpleNamespace(submit=lambda _model, *, execute, **_kwargs: execute())
    service.runtime = SimpleNamespace(request=request, model_digest=digest, _recheck_expected_model_digest=verify)
    service.generation_cache = SimpleNamespace(enabled=True, get_or_compute=compute)
    service.semantic_cache = SimpleNamespace(enabled=False)
    return service, counts


@pytest.mark.parametrize('expected_digest', [False, True])
def test_proxy_blocks_prior_exact_cache_and_digest_probe(tmp_path, expected_digest):
    service, counts = proxy(tmp_path)
    payload = {'model': MINI, 'prompt': 'Fixture synthetic result'}
    if expected_digest:
        payload['expected_model_digest'] = DIGEST
    invoke = lambda: service.proxy_request('/api/generate', payload, source='proxy:test')
    assert invoke()['response'] == 'result'
    assert invoke()['_local_ai_cache']['hit']
    assert counts['request'] == 1
    before = counts.copy()
    service.config['llama_cpp'] = selected_cfg(tmp_path, MINI)
    result = invoke()
    assert result['error_code'] == REASON and result['request_not_sent']
    assert counts == before
    service.config['llama_cpp']['models'].pop(MINI)
    assert invoke()['_local_ai_cache']['hit'] and counts['request'] == 1


@pytest.mark.parametrize('from_alias,to_alias,allowed', [(MINI, ORDINARY, True), (ORDINARY, MINI, False)])
def test_proxy_advisory_final_route_not_initial_alias_controls_guard(tmp_path, from_alias, to_alias, allowed):
    service, counts = proxy(tmp_path)
    service.config['llama_cpp'] = selected_cfg(tmp_path, MINI)
    service.router = SimpleNamespace(classify=lambda *_: {'model': from_alias})
    service._resolve_local_task_project = lambda _: (None, None, None, None)
    def advice(args, route, *a, **k):
        route['model'] = to_alias
        return {'model': to_alias}
    service._request_laya_model_route = advice
    result = service.proxy_request('/api/generate', {'model': from_alias, 'prompt': 'Synthetic repository request'},
                                   source='proxy:test', repository_root='fixture', model_route_requested=True)
    if allowed:
        assert result['response'] == 'result' and counts['request'] == 1
    else:
        assert result['error_code'] == REASON and not counts


@pytest.mark.parametrize('entry', ['prepare_model', 'request', 'request_stream', 'request_interruptible'])
def test_tiered_block_precedes_lock_digest_and_handoff(tmp_path, entry):
    counts = Counter(); r = object.__new__(TieredOllamaRuntime)
    r.config = config(tmp_path)
    r.fast = SimpleNamespace(basalt=None, magnitude=None)
    r._lock = RLock()
    def acquire(*_):
        counts['lock'] += 1
        r._lock.acquire()
        return None
    r._acquire_request_lock = acquire
    def dispatch(*_args, **_kwargs):
        counts['dispatch'] += 1
        return {'done': True, 'response': 'ordinary fixture'}
    target = SimpleNamespace(request=dispatch, request_stream=dispatch, request_interruptible=dispatch,
                             prepare_model=lambda *_a, **_kw: counts.update(['prepare']) or [])
    r._target = lambda *_a, **_kw: counts.update(['handoff']) or (target, 'fast')
    if entry == 'prepare_model':
        with pytest.raises(TimeoutError, match='not selected'):
            r.prepare_model(MINI)
    else:
        result = getattr(r, entry)('/api/chat', {'model': MINI, 'expected_model_digest': DIGEST},
                                  **({'on_chunk': None} if entry == 'request_stream' else
                                     {'should_stop': lambda: False} if entry == 'request_interruptible' else {}))
        assert result['error_code'] == REASON and result['request_not_sent']
    assert not counts


def test_default_metadata_cannot_claim_ordinary_artifact_for_blocked_native_model(tmp_path, monkeypatch):
    counts = Counter(); r = runtime(config(tmp_path), counts, monkeypatch)
    del r.model_digest
    def metadata(endpoint, payload, **kw):
        counts['metadata'] += 1
        return {'models': [{'name': MINI, 'digest': DIGEST}]} if endpoint == '/api/tags' else {'model': MINI, 'digest': DIGEST}
    r._request_json_interruptible = metadata
    original_request = r.request
    def read(endpoint, payload=None, **kw):
        if endpoint == '/api/tags':
            return metadata(endpoint, payload, **kw)
        return original_request(endpoint, payload, **kw)
    r.request = read
    assert r.model_digest(MINI, force_refresh=True) is None and not counts
    result = r.request('/api/show', {'model': MINI})
    assert result['error_code'] == REASON and not counts
    assert r.model_digest(MINI, force_refresh=True, native_ollama=True) == DIGEST and counts['metadata'] == 1
    assert r.native_ollama_metadata(MINI, '/api/show', timeout=1)['digest'] == DIGEST and counts['metadata'] == 2


def test_positive_native_provider_precedence_and_exact_case_boundary(tmp_path):
    from local_ai_hub.managed_routes import runtime_native_scope_rejection
    cfg = config(tmp_path)
    adapter = SimpleNamespace(basalt=SimpleNamespace(supports=lambda name: name == MINI))
    assert runtime_native_scope_rejection(cfg, adapter, MINI) is None
    adapter = SimpleNamespace(magnitude=SimpleNamespace(supports=lambda name: name == MINI))
    assert runtime_native_scope_rejection(cfg, adapter, MINI) is None
    assert runtime_native_scope_rejection(cfg, None, MINI)['error_code'] == REASON
    assert runtime_native_scope_rejection(cfg, None, MINI.upper()) is None
    assert runtime_native_scope_rejection(cfg, None, ORDINARY) is None
