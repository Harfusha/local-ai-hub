"""Synthetic opt-in strict managed vision; never invoke real native/model/network."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from local_ai_hub import llama_cpp_runtime as native
from local_ai_hub.scheduler import AffinityScheduler, Job
from local_ai_hub.ollama import OllamaRuntime
from tests.test_supervisor_vision_attestation import sibling
from tests.test_vision_service_orchestration import _Artifacts, _Runtime, _service
from tests.unit.test_resident_basalt_scheduler import Runtime

MODEL = 'fixture-vision'
CONTEXT = 8192
SCOPE = {'role': 'vision', 'context_tokens': CONTEXT}
IMAGE = 'data:image/png;base64,ZmFrZQ=='
CAPS = frozenset({'--no-models-autoload', '--models-autoload'})


def test_strict_preflight_requires_explicit_generation():
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.llama_cpp_managed = SimpleNamespace()
    candidate = {"model": MODEL}
    with patch.object(runtime, "managed_vision_candidate", return_value=candidate), \
         patch.object(runtime, "_managed_vision_identity", return_value=None) as verify:
        result = runtime.managed_vision_preflight(MODEL, candidate, resident_context_tokens=CONTEXT)
    verify.assert_called_once_with(MODEL, require_explicit_load=True)
    assert result["error_code"] == "resident_vision_unsupported"
    assert result["operation_not_started"] is True



def _explicit_config(config):
    llama = config['llama_cpp']
    llama.update(explicit_model_loads=True, lazy_load_models=True,
                 allow_cpu_fallback=False, managed_with_ollama=False)
    config['ollama'] = {'enabled': False}
    for route in llama['models'].values():
        route['context_length'] = CONTEXT


@pytest.mark.parametrize('enabled,device,caps,expected', [
    (False, 'CUDA0', CAPS, False),
    (True, 'CUDA0', CAPS, True),
    (True, 'CUDA0', frozenset(), False),
    (True, 'SYCL0', CAPS, False),
])
def test_exact_router_optional_no_autoload_policy(sibling, enabled, device, caps, expected):
    _explicit_config(sibling.config)
    sibling.config['llama_cpp']['explicit_model_loads'] = enabled
    args = sibling.owner._router_start_args(Path('llama-server.exe'), 12438, device, caps)
    assert (args.count('--no-models-autoload') == 1) is expected
    assert '--models-autoload' not in args


@pytest.mark.parametrize('argv', [[], ['--no-models-autoload'],
    ['--no-models-autoload', '--models-autoload'], ['--no-models-autoload'] * 2])
def test_supervisor_strict_proof_is_actual_generation_not_config(sibling, argv):
    _explicit_config(sibling.config)
    sibling.owner._write_preset(device='CUDA0')
    sibling.owner._managed_process.args = [sibling.owner._managed_process.args[0], *argv]
    with patch.object(native.os, 'getpid', return_value=101):
        assert sibling.owner.publish_supervisor_vision_owner()
    with patch.object(native.os, 'getpid', return_value=102):
        assert sibling.client.supervisor_vision_identity(sibling.model) is not None
        exact = sibling.client.supervisor_vision_identity(sibling.model, require_explicit_load=True)
        assert (exact is not None) is (argv == ['--no-models-autoload'])
        sibling.listener[0] = 999
        assert sibling.client.supervisor_vision_identity(sibling.model, require_explicit_load=True) is None


@pytest.mark.parametrize('scope', [SCOPE, True, {'role': 'general', 'context_tokens': CONTEXT},
                                  {'role': 'vision', 'context_tokens': True}])
def test_strict_unsupported_or_malformed_never_enters_ordinary_vision(scope):
    runtime = _Runtime(); artifacts = _Artifacts()
    result = _service(runtime, artifacts).run({'image': IMAGE, 'resident_only': scope})
    assert result['success'] is False
    assert result['operation_not_started'] and result['request_not_sent']
    assert result['error_code'] in {'resident_vision_unsupported', 'invalid_request'}
    assert runtime.calls == [] and artifacts.put_calls == []


def test_strict_compare_cannot_drop_resident_scope(monkeypatch):
    runtime = _Runtime(); service = _service(runtime, _Artifacts())
    monkeypatch.setattr(service, '_compare_artifacts', lambda *args: pytest.fail('compare dropped resident scope'))
    result = service.run({'image': IMAGE, 'baseline_screenshot_artifact_id': 'synthetic', 'resident_only': SCOPE})
    assert result['success'] is False and result['request_not_sent']
    assert runtime.calls == []


def test_ordinary_vision_omission_preserves_existing_route():
    runtime = _Runtime(); result = _service(runtime, _Artifacts()).run({'image': IMAGE})
    assert result['success'] is True
    assert [item[0] for item in runtime.calls] == ['/api/show', '/api/generate']


@pytest.fixture
def vision_scheduler():
    class VisionRuntime(Runtime):
        @staticmethod
        def managed_vision_candidate(runtime, model):
            return {"success": True, "model": model}

        def managed_vision_preflight(self, model, candidate, *, resident_context_tokens, should_stop, deadline, proof):
            return None

    runtime = VisionRuntime()
    manager = AffinityScheduler(runtime, {'models': {'vision': MODEL},
        'scheduler': {'idle_timeout_seconds': 0, 'max_parallel': 1,
                      'model_vram_estimates_bytes': {MODEL: 1024**2}}, 'preprocessing': {'idle_grace_seconds': 0}})
    with manager._cond:
        manager._active_model = manager._verified_resident_model = MODEL
        manager._active_task_strategy = None
    try:
        yield manager, runtime
    finally:
        manager.close()


def test_resident_vision_active_scheduler_executes_without_prepare_switch_unload(vision_scheduler):
    manager, runtime = vision_scheduler
    calls = []
    result = manager.submit_resident_vision(MODEL, context_tokens=CONTEXT, wait_timeout=2,
        execute=lambda: calls.append('execute') or {'success': True})
    assert result['success'] is True and calls == ['execute']
    assert runtime.operations == []


@pytest.mark.parametrize('state', ['cold', 'wrong_model', 'switching', 'background_lease', 'pending'])
def test_resident_vision_never_preempts_or_queues_a_load(vision_scheduler, state):
    manager, runtime = vision_scheduler
    pending = Job(id=99, model='other', source='user', priority=9, execute=lambda: {'success': True})
    pending.capacity_retry_at = time.monotonic() + 60
    with manager._cond:
        if state == 'cold': manager._active_model = None
        elif state == 'wrong_model': manager._active_model = 'other'
        elif state == 'switching': manager._switching = True
        elif state == 'background_lease': manager._background_gpu_lease = True
        elif state == 'pending': manager._pending.append(pending)
    try:
        result = manager.submit_resident_vision(MODEL, context_tokens=CONTEXT, wait_timeout=2,
            execute=lambda: pytest.fail('unstarted request must never send'))
        assert result['error_code'] == 'resident_vision_unavailable'
        assert result['operation_not_started'] and result['request_not_sent']
        assert runtime.operations == []
    finally:
        with manager._cond:
            manager._switching = manager._background_gpu_lease = False
            if pending in manager._pending: manager._pending.remove(pending)


def test_expired_resident_vision_eligibility_cannot_choose_switch(vision_scheduler):
    manager, runtime = vision_scheduler
    with manager._cond:
        job = Job(id=100, model=MODEL, source='vision:resident-only', priority=5,
                  execute=lambda: pytest.fail('stale strict job'), resident_vision_context=CONTEXT)
        manager._pending.append(job)
        manager._active_model = 'other'
        assert manager._eligible_jobs(time.monotonic()) == []
        assert job.done.is_set() and job.result['operation_not_started'] and job.result['request_not_sent']
    assert runtime.operations == []


@pytest.mark.parametrize('context', [None, 4096, 8192])
def test_strict_managed_preflight_requires_actual_loaded_context_and_noautoload(sibling, context):
    _explicit_config(sibling.config)
    sibling.owner._write_preset(device='CUDA0')
    sibling.owner._managed_process.args += ['--no-models-autoload']
    with patch.object(native.os, 'getpid', return_value=101):
        assert sibling.owner.publish_supervisor_vision_owner()
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = sibling.config
    runtime.llama_cpp_managed = sibling.client
    runtime.basalt = None
    runtime.llama_cpp = SimpleNamespace(managed_runtime=sibling.client, model_capabilities=lambda model: {
        'model': model, 'details': {'architecture': {'input_modalities': ['image']}}})
    runtime.loaded_model_inventory = lambda **kwargs: {'complete': True, 'models': [{
        'name': sibling.model, 'model': sibling.model, 'served_model': sibling.alias,
        'endpoint_url': sibling.url, 'backend': 'llama.cpp-cuda', 'status': 'loaded', 'context_length': context}]}
    with patch.object(native.os, 'getpid', return_value=102):
        candidate = runtime.managed_vision_candidate(sibling.model)
        proof = {}
        result = runtime.managed_vision_preflight(sibling.model, candidate, proof=proof, resident_context_tokens=CONTEXT)
        if context == CONTEXT:
            assert result is None and proof['verify']()
            sibling.listener[0] = 999
            assert not proof['verify']()
        else:
            assert result['operation_not_started'] and result['request_not_sent'] and proof == {}


def test_direct_owned_explicit_vision_generation_requires_actual_argv(sibling):
    _explicit_config(sibling.config)
    sibling.owner._write_preset(device='CUDA0')
    sibling.owner._managed_process.args += ['--no-models-autoload']
    assert sibling.owner.explicit_vision_load_identity(sibling.model) is not None
    sibling.owner._managed_process.args.remove('--no-models-autoload')
    assert sibling.owner.explicit_vision_load_identity(sibling.model) is None


@pytest.mark.parametrize('context,args,expected', [
    (8192, ['--ctx-size', '8192'], 8192), (8192, [], None), (8192, ['--ctx-size', '4096'], None),
])
def test_native_context_capability_requires_actual_loaded_argv(context, args, expected):
    from local_ai_hub.llama_cpp import LlamaCppRouter
    router = object.__new__(LlamaCppRouter)
    router.settings = {'explicit_model_loads': True}
    router._entry = lambda model: ({'served_model': model}, 'http://127.0.0.1:12438')
    router._healthy = lambda *a, **k: True
    router._model_info = lambda *a, **k: {MODEL: {'context_length': context,
        'status': {'value': 'loaded', 'args': args}, 'architecture': {'input_modalities': ['image']}}}
    result = router.model_capabilities(MODEL)
    assert result['details'].get('loaded_context_length') == expected
    router.settings = {'explicit_model_loads': False}
    assert 'loaded_context_length' not in router.model_capabilities(MODEL)['details']


@pytest.mark.parametrize('post_error', [False, True])
def test_strict_service_never_calls_ordinary_submit_or_retries_native_error(post_error):
    class Runtime(_Runtime):
        def managed_vision_candidate(self, model):
            assert model == 'local-vl'
            return {'alias': 'native-image', 'url': 'http://127.0.0.1:12438'}
        def managed_vision_preflight(self, model, candidate, *, resident_context_tokens, proof, **kwargs):
            assert resident_context_tokens == CONTEXT
            self.calls.append(('preflight', candidate, 0))
            proof.update(runtime=self, model=model, alias=candidate['alias'], url=candidate['url'], verify=lambda: True)
        def request(self, endpoint, payload, **kwargs):
            result = super().request(endpoint, payload, **kwargs)
            if post_error:
                return {'success': False, 'error': 'temporarily unavailable', 'request_not_sent': False}
            return result
    runtime = Runtime()
    service = _service(runtime, _Artifacts())
    service.config['llama_cpp'] = {'explicit_model_loads': True}
    def strict(model, *, context_tokens, execute, **kwargs):
        assert model == 'local-vl' and context_tokens == CONTEXT
        return execute()
    service.scheduler = SimpleNamespace(submit=lambda *a, **k: pytest.fail('must not use ordinary submit'), submit_resident_vision=strict)
    result = service.run({'image': IMAGE, 'resident_only': SCOPE})
    assert [call[0] for call in runtime.calls] == ['preflight', '/api/generate']
    if post_error:
        assert result['success'] is False and result['retryable'] is False and result['request_not_sent'] is False
    else:
        assert result['success'] is True


def test_explicit_model_load_requires_selected_cuda_vision_and_allows_separate_ollama():
    import copy
    import tomllib
    from local_ai_hub.config import ConfigError, validate_config
    config = tomllib.loads((Path.cwd() / 'defaults.toml').read_text(encoding='utf-8'))
    config['models']['vision'] = MODEL
    config['ollama']['enabled'] = False
    config['features']['vision'] = True
    llama = config['llama_cpp']
    llama.pop('managed_model_logical', None)
    llama.pop('managed_model_sha256', None)
    llama.update(mode='on', backend='cuda', lazy_load_models=True, managed_with_ollama=False,
                 allow_cpu_fallback=False, fallback_to_ollama=False, managed_model_logicals=[MODEL], explicit_model_loads=True,
                 models={MODEL: {'url': 'http://127.0.0.1:12438', 'served_model': MODEL, 'context_length': CONTEXT,
                     'model_filename': 'q.gguf', 'model_sha256': 'a'*64, 'mmproj_filename': 'p.gguf', 'mmproj_sha256': 'b'*64}})
    validate_config(config)
    mixed = copy.deepcopy(config)
    mixed['ollama']['enabled'] = True
    validate_config(mixed)
    bad_dir = copy.deepcopy(config)
    bad_dir['llama_cpp']['model_dir'] = 'relative/models'
    with pytest.raises(ConfigError, match='model_dir'):
        validate_config(bad_dir)
    for invalid in ('boolean', 'fallback', 'projector', 'vision_disabled'):
        bad = copy.deepcopy(config)
        if invalid == 'boolean': bad['llama_cpp']['explicit_model_loads'] = 1
        elif invalid == 'fallback': bad['llama_cpp']['fallback_to_ollama'] = True
        elif invalid == 'projector': bad['llama_cpp']['models'][MODEL].pop('mmproj_filename')
        else: bad['features']['vision'] = False
        expected = {
            'boolean': 'explicit_model_loads must be a boolean',
            'fallback': 'lazy_load_models requires explicit managed CUDA routes',
            'projector': 'explicit_model_loads requires the selected managed CUDA vision route',
            'vision_disabled': 'explicit_model_loads requires the selected managed CUDA vision route',
        }[invalid]
        with pytest.raises(ConfigError, match=expected):
            validate_config(bad)


def test_exact_native_vision_load_can_coexist_with_separate_ollama_text(sibling):
    from local_ai_hub.llama_cpp_runtime import llama_cpp_managed_selected
    _explicit_config(sibling.config)
    sibling.config['ollama']['enabled'] = True
    sibling.owner._write_preset(device='CUDA0')
    sibling.owner._managed_process.args += ['--no-models-autoload']
    assert llama_cpp_managed_selected(sibling.config)
    assert sibling.owner.explicit_vision_load_identity(sibling.model) is not None


def test_managed_runtime_uses_configured_central_model_directory(tmp_path):
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
    central_model_dir = tmp_path / 'central-models'
    owner = LlamaCppManagedRuntime({
        'server': {'state_dir': str(tmp_path / 'state')},
        'llama_cpp': {'mode': 'on', 'backend': 'cuda', 'model_dir': str(central_model_dir)},
    })
    assert owner.model_dir == central_model_dir.resolve()


def test_explicit_false_preserves_auto_native_profile_default(tmp_path, monkeypatch):
    import local_ai_hub.hardware as hw
    from local_ai_hub.config import load_config
    detected = {'platform': 'win32', 'arch': 'AMD64', 'profile': 'high',
                'gpus': [{'vendor': 'nvidia', 'name': 'RTX fixture', 'vram_mb': 16384}], 'ram': {'total_gb': 32}}
    monkeypatch.setattr(hw, 'detect_hardware', lambda *a, **k: dict(detected))
    path = tmp_path / 'config.toml'
    base = f'[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n[ollama]\nenabled = true\n[hardware]\nprofile = "auto"\nauto_tune = true\n'
    path.write_text(base, encoding='utf-8')
    omitted = load_config(str(path), include_capability_evidence=False)
    path.write_text(base + '[llama_cpp]\nexplicit_model_loads = false\n', encoding='utf-8')
    explicit = load_config(str(path), include_capability_evidence=False)
    assert omitted['llama_cpp']['managed_with_ollama'] is True
    assert explicit['llama_cpp']['managed_with_ollama'] is True
    assert explicit['llama_cpp']['managed_model_logicals'] == omitted['llama_cpp']['managed_model_logicals']
    assert explicit['models'] == omitted['models']


def test_strict_specific_pre_cancelled_scheduler_is_unsent_and_does_not_prepare(vision_scheduler):
    import threading
    manager, runtime = vision_scheduler
    cancelled = threading.Event(); cancelled.set()
    result = manager.submit_resident_vision(MODEL, context_tokens=CONTEXT, wait_timeout=2, cancel_event=cancelled,
        execute=lambda: pytest.fail('cancelled resident vision must never dispatch'))
    assert result['error_code'] == 'resident_vision_unavailable'
    assert result['operation_not_started'] and result['request_not_sent']
    assert runtime.operations == [] and not manager._internal_gpu_uncertain
