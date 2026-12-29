import json
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from local_ai_hub.basalt_provider import BasaltProvider, BasaltRoute
from local_ai_hub.basalt_resource_guard import ResourceGuard, ResourceSample, ResourceTelemetryError
from local_ai_hub.basalt_runtime import BasaltConfig, BasaltRuntime, GIB, _safe_preparation_error


def config():
    return BasaltConfig(Path('basalt.exe'), Path('python.exe'), Path('model.basalt'), 'native')


def test_guard_failure_snapshot_is_same_owner_only_and_survives_owned_cleanup():
    runtime=BasaltRuntime(config()); owned=Mock(pid=77); owned.poll.return_value=None
    runtime._process=owned; runtime._process_created_at=100.0; runtime._port=12345
    owner=runtime._stream_owner()
    stamp=time.monotonic()
    initial=ResourceSample(0,'GPU-hidden-id',GIB,15*GIB,16*GIB,0,20*GIB,30*GIB,stamp,oldest_observation_at=stamp)
    stamp=time.monotonic()
    over=ResourceSample(0,'GPU-hidden-id',12*GIB,4*GIB,16*GIB,11*GIB,11*GIB,20*GIB,stamp,oldest_observation_at=stamp)
    guard=ResourceGuard(initial,ram_cap_bytes=10*GIB,vram_cap_bytes=13*GIB,ram_reserve_bytes=6*GIB,vram_reserve_bytes=2*GIB)
    runtime._resource_guard=guard
    with patch('local_ai_hub.basalt_resource_guard.sample_resources',return_value=over),patch('local_ai_hub.basalt_runtime.terminate_tree',return_value=True):
        runtime._start_resource_guard(guard)
        until=time.monotonic()+2
        while time.monotonic()<until and not (runtime.guard_failure_diagnostic(owner) or {}).get('cleanup_confirmed'):
            time.sleep(.01)
        d=runtime.guard_failure_diagnostic(owner)
    assert d['reason']=='owned_ram_cap_exceeded' and d['cleanup_confirmed'] is True
    assert d['sample']['owned_rss_bytes']==11*GIB and d['sample_is_trigger'] is True
    assert d['sample']['physical_available_bytes']==11*GIB and d['owned_generation_verified'] is True
    assert 'GPU-hidden-id' not in json.dumps(d)
    assert runtime.guard_failure_diagnostic((Mock(pid=77),100.0,12345)) is None
    assert runtime.guard_failure_diagnostic((owned,101.0,12345)) is None
    assert runtime.guard_failure_diagnostic((owned,100.0,12346)) is None
    d['sample']['owned_rss_bytes']=0
    assert runtime.guard_failure_diagnostic(owner)['sample']['owned_rss_bytes']==11*GIB
    with patch('local_ai_hub.basalt_runtime.sample_resources',return_value=initial):
        runtime._prepare_resource_guard()
    assert runtime.guard_failure_diagnostic(owner) is None


def test_guard_telemetry_error_last_sample_is_not_trigger():
    runtime=BasaltRuntime(config()); owned=Mock(pid=77); owned.poll.return_value=None
    runtime._process=owned; runtime._process_created_at=100.0; runtime._port=12345; owner=runtime._stream_owner()
    stamp=time.monotonic()
    initial=ResourceSample(0,'GPU-hidden-id',GIB,15*GIB,16*GIB,0,20*GIB,30*GIB,stamp,oldest_observation_at=stamp)
    guard=ResourceGuard(initial,ram_cap_bytes=10*GIB,vram_cap_bytes=13*GIB,ram_reserve_bytes=6*GIB,vram_reserve_bytes=2*GIB,failure_grace_seconds=0)
    runtime._resource_guard=guard
    with patch('local_ai_hub.basalt_resource_guard.sample_resources',side_effect=ResourceTelemetryError('private diagnostic')),patch('local_ai_hub.basalt_runtime.terminate_tree',return_value=True):
        runtime._start_resource_guard(guard)
        until=time.monotonic()+2
        while time.monotonic()<until and not (runtime.guard_failure_diagnostic(owner) or {}).get('cleanup_confirmed'):
            time.sleep(.01)
        d=runtime.guard_failure_diagnostic(owner)
    assert d['reason']=='resource_telemetry_unavailable' and d['sample_is_trigger'] is False
    assert 'private diagnostic' not in json.dumps(d)


@pytest.mark.parametrize('exc,kind,reason',[(TimeoutError('private'),TimeoutError,'deadline_expired'),(InterruptedError('private'),InterruptedError,'cancelled'),(RuntimeError('Basalt native plan failed'),RuntimeError,'native_plan_failed'),(ValueError('private'),RuntimeError,'invalid_configuration')])
def test_preparation_error_exposes_only_fixed_stage_reason(exc,kind,reason):
    result=_safe_preparation_error('native_plan',exc)
    assert isinstance(result,kind) and result.preparation_stage=='native_plan' and result.preparation_reason==reason
    assert 'private' not in str(result)


class FakeRuntime:
    ready=object()
    def __init__(self,scenario):self.scenario=scenario; self.owner=(object(),100.0,12345)
    def _stream_owner(self):return self.owner
    def guard_failure_diagnostic(self,owner):
        if self.scenario=='guard' and owner is self.owner:
            return {'reason':'owned_ram_cap_exceeded','owned_generation_verified':True,'cleanup_confirmed':True,'sample':{'owned_rss_bytes':11*GIB}}
        return None
    @contextmanager
    def open_stream(self,path,body,**kwargs):
        if self.scenario=='before':raise RuntimeError('private path')
        kwargs['on_dispatch'](time.time())
        if self.scenario=='guard':raise InterruptedError('private path')
        if self.scenario=='incomplete':yield ['data: {"model":"native","choices":[]}'];return
        yield ['data: {"model":"native","choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}','data: {"model":"native","choices":[],"usage":{"prompt_tokens":3,"completion_tokens":1}}','data: [DONE]']


def ask(fake,payload=None):
    return BasaltProvider(BasaltRoute('logical',config()),runtime=fake).request_stream('/api/generate',payload or {'model':'logical','prompt':'synthetic'},deadline=time.monotonic()+1)


def test_provider_exact_guard_diagnostic_never_retries_or_reclassifies_unknown():
    r=ask(FakeRuntime('guard'))
    assert r['native_guard']['reason']=='owned_ram_cap_exceeded' and r['native_transport_phase']=='dispatched'
    assert r['outcome_unknown'] is True and r['request_not_sent'] is False and r['retryable'] is False
    assert 'private path' not in json.dumps(r)


def test_provider_definite_predispatch_marks_operation_not_started():
    r=ask(FakeRuntime('before'))
    assert r['native_transport_phase']=='predispatch' and r['request_not_sent'] is True and r['operation_not_started'] is True
    assert r['outcome_unknown'] is False and not r['retryable']
    r=ask(FakeRuntime('before'),{'model':'wrong','prompt':'synthetic'})
    assert r['operation_not_started'] is True and r['native_transport_phase']=='predispatch'


def test_provider_incomplete_after_dispatch_unknown_terminal_result_unchanged():
    r=ask(FakeRuntime('incomplete'))
    assert r['native_transport_phase']=='dispatched' and r['outcome_unknown'] is True and r['request_not_sent'] is False
    assert r.get('operation_not_started') is not True and r['retryable'] is False
    good=ask(FakeRuntime('good'))
    assert good['done'] and good['response']=='ok' and 'native_guard' not in good and 'outcome_unknown' not in good


def test_transport_predispatch_owner_change_preserves_exact_guard_diagnostic():
    class Changed(FakeRuntime):
        @contextmanager
        def open_stream(self,path,body,**kwargs):
            self.ready=object()
            raise InterruptedError("private path")
            yield
    result=ask(Changed("guard"))
    assert result["error_code"]=="model_identity_changed"
    assert result["request_not_sent"] and result["operation_not_started"]
    assert result["outcome_unknown"] is False
    assert result["native_guard"]["reason"]=="owned_ram_cap_exceeded"
    assert "private path" not in json.dumps(result)
