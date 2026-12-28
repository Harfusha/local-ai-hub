"""Independent configured CUDA and Ollama lifecycle, using synthetic endpoints only."""
from __future__ import annotations

import time
import threading
import tomllib
from pathlib import Path

import pytest
from local_ai_hub.config import validate_config
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.supervisor import Supervisor
from local_ai_hub.llama_cpp_runtime import llama_cpp_managed_selected


def _runtime(tmp_path, *, separate=True, autostart=True):
    cfg = tomllib.loads(Path('defaults.toml').read_text(encoding='utf-8'))
    cfg['server'].update(state_dir=str(tmp_path), ollama_url='http://127.0.0.1:11434')
    cfg['headless']['autostart_ollama'] = autostart
    cfg['models']['vision'] = 'fixture-vision'
    cfg['features']['vision'] = True
    cfg['ollama']['enabled'] = separate
    llama = cfg['llama_cpp']
    llama.pop('managed_model_logical', None)
    llama.pop('managed_model_sha256', None)
    llama.update(mode='on', backend='cuda', lazy_load_models=True, managed_with_ollama=False,
                 allow_cpu_fallback=False, fallback_to_ollama=False,
                 managed_model_logicals=['fixture-vision'], explicit_model_loads=True,
                 models={'fixture-vision': {'url': 'http://127.0.0.1:12438', 'served_model': 'fixture-vision',
                     'context_length': 8192, 'model_filename': 'q.gguf', 'model_sha256': 'a'*64,
                     'mmproj_filename': 'p.gguf', 'mmproj_sha256': 'b'*64}})
    validate_config(cfg)
    assert llama_cpp_managed_selected(cfg)
    return OllamaRuntime(cfg)


def _fail(*_, **__):
    pytest.fail('unexpected external/native action')


@pytest.mark.parametrize('native_ready,ollama_online,autostart,ollama_started,expected,calls', [
    (True, False, True, True, True, ['native', 'probe', 'start']),
    (True, False, True, False, False, ['native', 'probe', 'start']),
    (True, False, False, False, False, ['native', 'probe']),
    (True, True, True, False, True, ['native', 'probe']),
    (False, False, True, False, False, ['native', 'probe', 'start']),
    (False, False, True, True, False, ['native', 'probe', 'start']),
    (False, True, True, False, False, ['native', 'probe']),
    (False, False, False, False, False, ['native', 'probe']),
])
def test_independent_lifecycle_requires_both_startup_routes(tmp_path, monkeypatch, native_ready,
        ollama_online, autostart, ollama_started, expected, calls):
    runtime = _runtime(tmp_path, autostart=autostart)
    observed = []
    monkeypatch.setattr(runtime.llama_cpp_managed, 'ensure_running', lambda **_: observed.append('native') or native_ready)
    monkeypatch.setattr(runtime.llama_cpp, 'refresh_owned_startup_cache', lambda: False)
    monkeypatch.setattr(runtime, '_startup_online', lambda **_: observed.append('probe') or ollama_online)
    monkeypatch.setattr(runtime, '_start_managed_server_locked', lambda **_: observed.append('start') or ollama_started)
    monkeypatch.setattr(runtime, 'request', _fail)
    assert runtime.ensure_running() is expected
    assert observed == calls


@pytest.mark.parametrize('native_online,ollama_online,expected,probes', [
    (True, True, True, ['native', 'ollama']),
    (True, False, False, ['native', 'ollama']),
    (False, True, False, ['native']),
    (False, False, False, ['native']),
])
def test_independent_health_requires_both_not_individual_cached_version(tmp_path, monkeypatch,
        native_online, ollama_online, expected, probes):
    runtime = _runtime(tmp_path)
    observed = []
    # Ordinary Ollama startup cache is not a combined readiness receipt.
    runtime._meta_cache.update(online=True, version='stale-ollama-version')
    runtime._meta_cache_at.update(online=time.monotonic(), version=time.monotonic())
    monkeypatch.setattr(runtime.llama_cpp_managed, 'is_online', lambda: observed.append('native') or native_online)
    monkeypatch.setattr(runtime.llama_cpp, 'is_online', lambda: native_online)

    def request(endpoint, **_):
        assert endpoint == '/api/version'
        observed.append('ollama')
        return {'version': 'fixture-version'} if ollama_online else {'error': 'offline'}

    monkeypatch.setattr(runtime, 'request', request)
    assert runtime.is_online() is expected
    assert runtime.version() == ('fixture-version' if expected else None)
    assert observed == probes


@pytest.mark.parametrize('native_stopped,ollama_stopped', [(True, True), (False, True), (True, False), (False, False)])
def test_independent_stop_attempts_both_owned_cleanup_paths(tmp_path, monkeypatch, native_stopped, ollama_stopped):
    runtime = _runtime(tmp_path)
    observed = []
    monkeypatch.setattr(runtime.llama_cpp_managed, 'stop', lambda: observed.append('native') or native_stopped)
    runtime._managed_process = object()  # Synthetic retained handle; actual cleanup seam below.
    monkeypatch.setattr(runtime, '_stop_managed_server_locked', lambda: observed.append('ollama') or ollama_stopped)
    assert runtime.stop_managed_server() is (native_stopped and ollama_stopped)
    assert observed == ['native', 'ollama']


def test_independent_borrowed_ollama_not_stopped(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    observed = []
    monkeypatch.setattr(runtime.llama_cpp_managed, 'ensure_running', lambda **_: True)
    monkeypatch.setattr(runtime.llama_cpp, 'refresh_owned_startup_cache', lambda: False)
    monkeypatch.setattr(runtime, '_startup_online', lambda **_: True)
    monkeypatch.setattr(runtime, '_start_managed_server_locked', _fail)
    monkeypatch.setattr(runtime.llama_cpp_managed, 'stop', lambda: observed.append('native') or True)
    monkeypatch.setattr(runtime, '_stop_managed_server_locked', _fail)
    assert runtime.ensure_running() is True
    assert runtime.stop_managed_server() is True
    assert observed == ['native']
    assert not runtime.managed_pid_path.exists() and not runtime.managed_owner_path.exists()


def test_exclusive_cuda_lifecycle_preserves_native_only(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path, separate=False)
    observed = []
    monkeypatch.setattr(runtime.llama_cpp_managed, 'ensure_running', lambda **_: observed.append('native') or True)
    monkeypatch.setattr(runtime.llama_cpp, 'refresh_owned_startup_cache', lambda: False)
    monkeypatch.setattr(runtime, '_startup_online', _fail)
    monkeypatch.setattr(runtime, '_start_managed_server_locked', _fail)
    monkeypatch.setattr(runtime.llama_cpp_managed, 'stop', lambda: observed.append('stop-native') or True)
    monkeypatch.setattr(runtime, '_stop_managed_server_locked', _fail)
    assert runtime.ensure_running() is True
    assert runtime.stop_managed_server() is True
    assert observed == ['native', 'stop-native']


def test_independent_lifecycle_refreshes_combined_readiness_after_start_or_stop(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    observed = []
    state = {'native': True, 'ollama': True}
    monkeypatch.setattr(runtime.llama_cpp_managed, 'is_online', lambda: observed.append('native') or state['native'])
    monkeypatch.setattr(runtime.llama_cpp, 'is_online', lambda: state['native'])

    def request(endpoint, **_):
        assert endpoint == '/api/version'
        observed.append('ollama')
        return {'version': 'fixture-version'} if state['ollama'] else {'error': 'offline'}

    monkeypatch.setattr(runtime, 'request', request)
    monkeypatch.setattr(runtime.llama_cpp_managed, 'ensure_running', lambda **_: state['native'])
    monkeypatch.setattr(runtime.llama_cpp, 'refresh_owned_startup_cache', lambda: False)
    monkeypatch.setattr(runtime, '_startup_online', lambda **_: state['ollama'])
    monkeypatch.setattr(runtime, '_start_managed_server_locked', lambda **_: False)
    monkeypatch.setattr(runtime.llama_cpp_managed, 'stop', lambda: True)
    assert runtime.is_online() is True
    state['ollama'] = False
    assert runtime.ensure_running() is False
    assert runtime.is_online() is False
    state['ollama'] = True
    assert runtime.ensure_running() is True
    assert runtime.is_online() is True
    state['native'] = False
    # The previously combined positive cache is not retained after explicit lifecycle stop.
    assert runtime.stop_managed_server() is True
    assert runtime.is_online() is False
    assert observed == ['native', 'ollama', 'native', 'ollama', 'native', 'ollama', 'native']


@pytest.mark.parametrize("native_ready", [True, False])
def test_independent_start_cancelled_after_native_does_not_start_ollama(tmp_path, monkeypatch, native_ready):
    runtime = _runtime(tmp_path)
    state = {'stop': False}

    def native(**_):
        state['stop'] = True
        return native_ready

    monkeypatch.setattr(runtime.llama_cpp_managed, 'ensure_running', native)
    monkeypatch.setattr(runtime.llama_cpp, 'refresh_owned_startup_cache', lambda: False)
    monkeypatch.setattr(runtime, '_startup_online', _fail)
    monkeypatch.setattr(runtime, '_start_managed_server_locked', _fail)
    assert runtime.ensure_running(should_stop=lambda: state['stop']) is False


@pytest.mark.parametrize('autostart,ollama_online,ollama_started,expected,calls', [
    (True, False, True, True, ['probe', 'start']),
    (True, False, False, False, ['probe', 'start']),
    (False, False, False, False, ['probe']),
    (True, True, False, True, ['probe']),
])
def test_supervisor_independent_ollama_does_not_start_lazy_native(tmp_path, monkeypatch,
        autostart, ollama_online, ollama_started, expected, calls):
    runtime = _runtime(tmp_path, autostart=autostart)
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = runtime.config
    supervisor.cfg = {'manage_ollama': True}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    supervisor._managed_llama_worker = None
    supervisor.runtime = runtime
    observed = []
    monkeypatch.setattr(runtime.llama_cpp_managed, 'ensure_running', _fail)
    monkeypatch.setattr(runtime.llama_cpp_managed, 'is_online', _fail)
    monkeypatch.setattr(runtime, '_startup_online', lambda **_: observed.append('probe') or ollama_online)
    monkeypatch.setattr(runtime, '_start_managed_server_locked', lambda **_: observed.append('start') or ollama_started)
    monkeypatch.setattr(runtime, 'request', _fail)
    assert supervisor._ensure_configured_backends() is expected
    assert observed == calls
    assert supervisor._managed_llama_worker is None


@pytest.mark.parametrize('separate,manage_ollama,stopping,expected', [
    (True, False, False, None),
    (False, True, False, None),
    (True, True, True, False),
])
def test_supervisor_independent_route_respects_disabled_exclusive_and_cancelled(tmp_path, monkeypatch,
        separate, manage_ollama, stopping, expected):
    runtime = _runtime(tmp_path, separate=separate)
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = runtime.config
    supervisor.cfg = {'manage_ollama': manage_ollama}
    supervisor.stopping = stopping
    supervisor._stop_event = threading.Event()
    supervisor._managed_llama_worker = None
    supervisor.runtime = runtime
    monkeypatch.setattr(runtime.llama_cpp_managed, 'ensure_running', _fail)
    monkeypatch.setattr(runtime, '_startup_online', _fail)
    monkeypatch.setattr(runtime, '_start_managed_server_locked', _fail)
    assert supervisor._ensure_configured_backends() is expected
    assert supervisor._managed_llama_worker is None
    if not separate:
        assert runtime.ensure_independent_ollama() is False


def test_supervisor_ordinary_and_eager_managed_modes_preserve_prior_policy(monkeypatch):
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.cfg = {'manage_ollama': True}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    calls = []
    from types import SimpleNamespace
    supervisor.runtime = SimpleNamespace(ensure_running=lambda: calls.append('ordinary') or True,
                                         ensure_independent_ollama=_fail)
    monkeypatch.setattr(supervisor, '_start_managed_llama_cpp', lambda: calls.append('native-worker'))
    supervisor.config = {'ollama': {'enabled': True}, 'llama_cpp': {'mode': 'off'}}
    assert supervisor._ensure_configured_backends() is True
    assert calls == ['ordinary']
    calls.clear()
    supervisor.config = {'ollama': {'enabled': True}, 'llama_cpp': {'mode': 'on', 'managed_with_ollama': True}}
    assert supervisor._ensure_configured_backends() is True
    assert calls == ['native-worker', 'ordinary']
    calls.clear()
    supervisor.config = {'ollama': {'enabled': False}, 'llama_cpp': {'mode': 'on'}}
    assert supervisor._ensure_configured_backends() is None
    assert calls == ['native-worker']
