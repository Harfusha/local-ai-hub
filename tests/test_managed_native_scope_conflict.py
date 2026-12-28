"""Mapped but unselected native identities must not become ordinary fallback."""
from __future__ import annotations

from collections import Counter
from io import BytesIO
from threading import RLock

import pytest

from local_ai_hub.config import deep_merge
from local_ai_hub.features import FeatureSet
from local_ai_hub.llama_cpp import LlamaCppRouter
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub import ollama as ollama_module
from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from local_ai_hub.execution_admission import qualification_boundary

MINI = 'minicpm5:15b-a2.5b-q4-k-m'
VISION = 'qwen3.5:9b-nvfp4-vision'
QWEN27 = 'qwen3.8:27b-iq3-s'
ORDINARY = 'fixture:ordinary'
REASON = 'managed_native_model_not_selected'
URL = 'http://127.0.0.1:11434'
DIGEST = '1' * 64


def config(tmp_path=None, *, fallback=False, selected=None, mode='on', maps=True):
    # The actual failure's configuration shape: roles and model map survive
    # while the runtime override replaces the entire selected-model list.
    route = lambda alias: {'url': 'http://127.0.0.1:12438', 'served_model': alias,
                           'model_filename': alias + '.gguf', 'model_sha256': '2' * 64,
                           'context_length': 131072, 'gpu_layers': 99}
    base = {'ollama': {'enabled': True, 'request_attempts': 1},
            'models': {'fast_code': MINI, 'primary': MINI, 'general': MINI,
                       'heavy_code': MINI, 'reasoning': MINI, 'opencode': MINI,
                       'draft': MINI, 'background': MINI, 'context_relevance': MINI},
            'llama_cpp': {'mode': mode, 'backend': 'cuda', 'managed_with_ollama': True,
                          'managed_model_logicals': [MINI, QWEN27],
                          'models': {MINI: route('hub-minicpm5-15b'), QWEN27: route('hub-qwen27'),
                                     VISION: route('high-qwen35-nvfp4-vision')} if maps else {},
                          'model_load_timeout_seconds': 1},
            'scheduler': {'max_parallel': 1, 'model_vram_estimates_bytes': {MINI: 1024**3}},
            'hardware': {'profile': 'high'}, '_hardware': {'profile': 'high'}}
    if tmp_path is not None:
        base['server'] = {'state_dir': str(tmp_path)}
    return deep_merge(base, {'llama_cpp': {'managed_model_logicals': selected or [VISION],
                                         'managed_with_ollama': False, 'lazy_load_models': True,
                                         'fallback_to_ollama': fallback, 'allow_cpu_fallback': False}})


def resource_status():
    return {'available': True, 'telemetry_stale': False, 'sample_age_seconds': 0.0,
            'vram_total_mb': 24576, 'vram_available_mb': 20480,
            'pressure_level': 'nominal', 'context_budget_factor': 1.0, 'throttle_background': False}


def runtime(cfg, counters, monkeypatch, *, resident=False, resident_digest=DIGEST):
    r = object.__new__(OllamaRuntime)
    r.config = cfg
    r.timeout = 2.0
    r.base_url = URL
    r.llama_cpp = LlamaCppRouter(cfg)
    r._mixed_provider_lock = RLock()
    r.basalt = None
    r.magnitude = None
    r.resource_status = resource_status
    def ensure_native(*args, **kwargs):
        counters['native_prepare'] += 1
        # Native selection is the actual LlamaCppRouter's lookup, not a
        # mocked acceptance decision. No file, socket or hardware is used.
        return r.llama_cpp._entry(args[0]) is not None
    r.llama_cpp.ensure_model = ensure_native
    r.ensure_running = lambda **_: counters.update(['ordinary_start']) or False
    r.loaded_models = lambda: []
    r.loaded_model_details = lambda **_: []
    r.supports_post_unload_admission = lambda *a, **k: False
    def inventory(**kwargs):
        counters['inventory'] += 1
        rows = [{'name': MINI, 'model': MINI, 'backend': 'ollama', 'digest': resident_digest,
                 'endpoint_id': URL, 'endpoint_url': URL, 'status': 'loaded'}] if resident else []
        return {'complete': True, 'models': rows}
    r.loaded_model_inventory = inventory
    def digest(*a, **kwargs):
        counters['digest'] += 1
        return DIGEST
    r.model_digest = digest
    def http(req, timeout):
        counters['http'] += 1
        assert req.full_url.startswith(URL)
        return BytesIO(b'{"model":"fixture","response":"ok","done":true,"done_reason":"stop","prompt_eval_count":3,"eval_count":1}\n')
    monkeypatch.setattr(ollama_module, 'urlopen', http)
    return r


def test_exact_merge_keeps_mappings_but_removes_text_native_selection(tmp_path):
    cfg = config(tmp_path)
    assert cfg['models']['fast_code'] == MINI
    assert set(cfg['llama_cpp']['models']) == {MINI, QWEN27, VISION}
    assert cfg['llama_cpp']['managed_model_logicals'] == [VISION]
    router = LlamaCppRouter(cfg)
    assert not router.supports_model(MINI) and not router.supports_model(QWEN27)
    assert router.supports_model(VISION)


def test_cold_preparation_rejects_before_any_provider_action(tmp_path, monkeypatch):
    counters = Counter(); r = runtime(config(tmp_path), counters, monkeypatch)
    assert not r.requires_post_unload_admission(MINI)
    with pytest.raises(TimeoutError, match='not selected') as caught:
        r.prepare_model(MINI)
    assert caught.value.operation_not_started is True
    assert counters == Counter()


def test_scheduler_rejects_exact_route_without_uncertain_gpu_fence(tmp_path, monkeypatch):
    counters = Counter(); cfg = config(tmp_path); r = runtime(cfg, counters, monkeypatch)
    scheduler = AffinityScheduler(r, cfg)
    try:
        result = scheduler.submit(MINI, source='assist:summarize', wait_timeout=3,
                                  execute=lambda: counters.update(['execute']) or {'success': True})
    finally:
        scheduler.close()
    assert result['success'] is False
    assert result['error_code'] == 'model_preparation_failed'
    assert result['preparation_failure'] == {'model': MINI, 'stage': 'model_preparation',
                                              'reason': REASON, 'generation_dispatched': False,
                                              'operation_not_started': True}
    assert result['operation_not_started'] and result['request_not_sent']
    assert result['terminal'] and result['retryable'] is False and not result.get('outcome_unknown')
    assert counters['native_prepare'] == counters['ordinary_start'] == counters['execute'] == counters['http'] == 0


@pytest.mark.parametrize('entry', ['request', 'request_stream', '_request_stream_impl'])
@pytest.mark.parametrize('with_digest', [False, True])
def test_dormant_or_warm_same_name_ordinary_cannot_dispatch(tmp_path, monkeypatch, entry, with_digest):
    counters = Counter(); r = runtime(config(tmp_path), counters, monkeypatch, resident=True)
    payload = {'model': MINI, 'prompt': 'fixture', 'options': {'num_predict': 1}}
    if with_digest:
        payload['expected_model_digest'] = DIGEST
    fn = getattr(r, entry)
    result = fn('/api/generate', payload, **({} if entry == 'request' else {'on_chunk': None}))
    assert result['error_code'] == REASON
    assert result['operation_not_started'] and result['request_not_sent']
    assert result['terminal'] and result['retryable'] is False
    assert counters == Counter()


def test_force_ordinary_is_not_implicit_authority(tmp_path, monkeypatch):
    counters = Counter(); r = runtime(config(tmp_path), counters, monkeypatch)
    result = r.request_stream('/api/generate', {'model': MINI, 'prompt': 'fixture'}, None, force_ollama=True)
    assert result['error_code'] == REASON and not counters


def test_unrelated_ordinary_route_not_blocked(tmp_path, monkeypatch):
    counters = Counter(); r = runtime(config(tmp_path), counters, monkeypatch)
    result = r.request_stream('/api/generate', {'model': ORDINARY, 'prompt': 'fixture'}, None)
    assert 'error' not in result and result['done'] is True
    assert counters['http'] == 1
    with pytest.raises(RuntimeError, match='Ollama is not available'):
        r.prepare_model(ORDINARY)
    assert counters['ordinary_start'] == counters['native_prepare'] == 1


def test_explicit_ordinary_qualification_is_exact_and_keeps_budget(tmp_path, monkeypatch):
    counters = Counter(); cfg = config(tmp_path); r = runtime(cfg, counters, monkeypatch)
    payload = {'model': MINI, 'prompt': 'fixture', 'options': {'num_predict': 1}}
    budget = ExecutionBudget.from_request(cfg)
    with execution_budget_scope(budget):
        budget.reserve(MINI, 5, 1)
        with qualification_boundary(cfg, endpoint='/api/generate', payload=payload, provider='ollama'):
            rejected = r.request_stream('/api/generate', {**payload, 'prompt': 'foreign'}, None, force_ollama=True)
            assert rejected['error_code'] == REASON and not counters
            result = r.request_stream('/api/generate', payload, None, force_ollama=True)
        assert 'error' not in result and result['done'] is True
        assert budget.snapshot()['usage']['physical_calls'] == 1
    assert counters['http'] == 1


@pytest.mark.parametrize('identity_matches', [True, False])
def test_exact_owned_inventory_unload_retains_physical_identity_fence(tmp_path, monkeypatch, identity_matches):
    counters = Counter(); r = runtime(config(tmp_path), counters, monkeypatch, resident=True,
                                     resident_digest=DIGEST if identity_matches else '3' * 64)
    payload = {'model': MINI, 'prompt': '', 'options': {'num_predict': 0}, 'keep_alive': 0}
    result = r._request_stream_tracked(
                               '/api/generate', payload, None, force_ollama=True, exact_unload=(URL, DIGEST))
    if identity_matches:
        assert 'error' not in result and counters['http'] == 1
    else:
        assert result['error_code'] == 'model_identity_changed' and counters['http'] == 0
    assert counters['inventory'] == 1 and counters['digest'] == 0


def test_feature_advertisement_does_not_count_omitted_mapped_alias(tmp_path):
    cfg = config(tmp_path)
    result = FeatureSet(cfg)
    assert MINI not in result._configured_text_models and not result.tasks
    assert result.ollama and result.llama_cpp
    cfg['models']['primary'] = cfg['models']['general'] = ORDINARY
    result = FeatureSet(cfg)
    assert ORDINARY in result._configured_text_models and result.tasks
    assert MINI not in result._configured_text_models


@pytest.mark.parametrize('kwargs', [{'fallback': True}, {'selected': [MINI, VISION]}, {'mode': 'off'}, {'maps': False}])
def test_scope_predicate_only_excludes_exact_managed_no_fallback_map(tmp_path, kwargs):
    from local_ai_hub.managed_routes import mapped_native_model_excluded
    assert not mapped_native_model_excluded(config(tmp_path, **kwargs)['llama_cpp'], MINI)
