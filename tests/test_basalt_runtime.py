from pathlib import Path
from unittest.mock import Mock, patch
import time

import pytest
from local_ai_hub.basalt_runtime import BasaltConfig, BasaltRuntime, GIB, MIB, validate_plan


def config():
    return BasaltConfig(Path('basalt.exe'), Path('python.exe'), Path('model.basalt'), 'native-model')


def plan():
    return {'model': 'native-pack', 'arch': 'qwen4exp', 'cards': [{'visible':0,'smi':0}],
            'memory': {'verdict':'ram','context':32768,'kv':'int8',
                       'cards':[{'device':0,'used':12*GIB,'free':15*GIB}],
                       'host': {'expert_bytes':12*GIB,'pinned':500*MIB,'ple':0,'pageable':0,'available':20*GIB}}}


def _fresh_guard():
    from types import SimpleNamespace
    from local_ai_hub.basalt_resource_guard import ResourceSample
    stamp = time.monotonic()
    return SimpleNamespace(baseline=ResourceSample(0, "GPU-fixture", 4*GIB, 12*GIB, 16*GIB,
                                                   0, 20*GIB, 20*GIB, stamp, oldest_observation_at=stamp))


def test_native_plan_accepts_bounded_residency():
    validate_plan(plan(), config(), 20*GIB)


def test_gpu_placed_plan_keeps_only_small_physical_os_reserve():
    native = plan()
    native["memory"]["host"].update(expert_bytes=0, pinned=0, ple=0, pageable=0, available=GIB, total=0)
    cfg = config()
    validate_plan(native, cfg, GIB)
    assert BasaltRuntime(cfg)._entry(native)["ram-reserve-mib"] == 512


def test_native_plan_refusal_is_confirmed_unstarted_after_cleanup():
    runtime = BasaltRuntime(config())
    with patch.object(runtime, '_validate_config'), patch.object(
        runtime, '_plan', side_effect=RuntimeError('Basalt RAM reserve low')
    ), patch.object(runtime, '_prepare_resource_guard') as guard:
        with pytest.raises(RuntimeError) as failure:
            runtime.start()
    assert failure.value.operation_not_started is True
    assert failure.value.preparation_reason == 'native_plan_ram_reserve_low'
    guard.assert_not_called()


def test_native_plan_cleanup_failure_cannot_claim_unstarted():
    runtime = BasaltRuntime(config())
    with patch.object(runtime, 'close', side_effect=[None, RuntimeError('cleanup failed')]), patch.object(
        runtime, '_validate_config'
    ), patch.object(runtime, '_plan', side_effect=RuntimeError('Basalt RAM reserve low')):
        with pytest.raises(RuntimeError) as failure:
            runtime.start()
    assert not getattr(failure.value, 'operation_not_started', False)
    assert failure.value.preparation_stage == 'cleanup'
    runtime.close()


@pytest.mark.parametrize(('field', 'reason'), [
    ('verdict', 'native_plan_verdict_refused'),
    ('devices', 'native_plan_device_count_invalid'),
])
def test_native_plan_distinguishes_refusal_from_invalid_device_count(field, reason):
    from local_ai_hub.basalt_runtime import _safe_preparation_error

    p = plan()
    if field == 'verdict':
        p['memory']['verdict'] = 'no'
    else:
        p['cards'] = []
    with pytest.raises(RuntimeError) as failure:
        validate_plan(p, config(), 20*GIB)
    safe = _safe_preparation_error('native_plan', failure.value)
    assert safe.preparation_reason == reason


@pytest.mark.parametrize('mutate', [
    lambda p: p['memory'].update(verdict='no'),
    lambda p: p['cards'][0].update(smi=1),
    lambda p: p['memory']['cards'][0].update(free=13*GIB),
    lambda p: p['memory']['cards'][0].update(used=14*GIB),
    lambda p: p['memory']['host'].update(pinned=5*GIB),
    lambda p: p['memory']['host'].pop('pageable'),
    lambda p: p['memory'].update(context=1024),
])
def test_native_plan_rejects_bad_budget_or_identity(mutate):
    p = plan(); mutate(p)
    with pytest.raises(RuntimeError):
        validate_plan(p, config(), 20*GIB)


def test_native_plan_respects_actual_physical_memory():
    with pytest.raises(RuntimeError):
        validate_plan(plan(), config(), 6*GIB)


def test_constructor_does_not_spawn_and_close_only_owned_handle():
    with patch('local_ai_hub.basalt_runtime.popen_managed') as spawn, patch('local_ai_hub.basalt_runtime.terminate_tree',return_value=True) as kill:
        runtime = BasaltRuntime(config()); runtime.close()
        spawn.assert_not_called(); kill.assert_not_called()
        process = Mock(pid=123); process.poll.return_value=None
        runtime._process=process; runtime.close()
        kill.assert_called_once_with(123,process_handle=process,grace_seconds=3)


def test_ownership_checks_listener_pid_and_loopback(tmp_path):
    runtime=BasaltRuntime(config());runtime._port=32123
    runtime._process=Mock(pid=77);runtime._process.poll.return_value=None
    runtime._process_created_at=100.0
    runtime._temp=Mock(name='owned-dir');runtime._temp.name=str(tmp_path)
    root=Mock(pid=77);root.create_time.return_value=100.0;root.exe.return_value=str(runtime.config.executable)
    root.is_running.return_value=True
    root.cmdline.return_value=[str(runtime.config.executable),'serve','--config',str(tmp_path/'config.json'),'--api-key-file',str(tmp_path/'api-key')]
    child=Mock(pid=88);child.create_time.return_value=101.0;child.is_running.return_value=True;child.parent.return_value=root
    child.cmdline.return_value=[str(runtime.config.python),'-m','serve.server','--engine-bin',str(runtime.config.executable),'--config',str(tmp_path/'config.json'),'--api-key-file',str(tmp_path/'api-key')]
    foreign=Mock(pid=89);foreign.create_time.return_value=101.0;foreign.is_running.return_value=True;foreign.parent.return_value=None
    foreign.cmdline.return_value=child.cmdline.return_value
    # psutil returns a tuple-like address with named ip/port fields.
    from collections import namedtuple
    Address = namedtuple("Address", "ip port")
    connection=Mock(status='LISTEN',pid=77,laddr=Address('127.0.0.1',32123))
    with patch('local_ai_hub.basalt_runtime.psutil.net_connections',return_value=[connection]), patch('local_ai_hub.basalt_runtime.psutil.Process',side_effect=lambda pid:{77:root,88:child,89:foreign}[pid]):
        assert runtime._owns_listener()
        connection.pid=88;assert runtime._owns_listener()
        connection.pid=89;assert not runtime._owns_listener()
        connection.pid=88;connection.laddr=Address('0.0.0.0',32123);assert not runtime._owns_listener()
        connection.laddr=Address('127.0.0.1',32123)
        correct=child.cmdline.return_value
        child.cmdline.return_value=correct[:-1]+[str(tmp_path/'foreign-key')];assert not runtime._owns_listener()
        child.cmdline.return_value=correct
        root.create_time.return_value=500.0;assert not runtime._owns_listener()


def test_no_stream_before_ready_and_no_actual_request():
    runtime=BasaltRuntime(config())
    with pytest.raises(RuntimeError):
        with runtime.open_stream('/v1/chat/completions',{'model':'native-model'},deadline=time.monotonic()+1):
            pytest.fail('must not dispatch')


def test_rejects_redirect_or_changed_route_before_send():
    from contextlib import contextmanager
    runtime=BasaltRuntime(config());runtime._port=32001;runtime._key='private-key'
    @contextmanager
    def fake_open(request,deadline,should_stop,before_send,on_dispatch):
        assert request.get_header('Authorization')=='Bearer private-key'
        before_send(request.full_url,('127.0.0.1',32001))
        before_send(request.full_url,('127.0.0.1',32001))
        yield Mock()
    with patch.object(runtime,'_owns_listener',return_value=True), patch('local_ai_hub.basalt_runtime._open_interruptible_response',fake_open):
        with pytest.raises(RuntimeError,match='route identity changed'):
            with runtime._open('/health',None,time.monotonic()+1,None):
                pytest.fail('redirect must not dispatch')


def test_start_requires_native_health_and_model_identity(tmp_path):
    runtime=BasaltRuntime(config());process=Mock(pid=321);process.poll.return_value=None
    health={'service':'basalt','model':'native-model','loaded':True,'api_key':True,'max_context':32768}
    model={'id':'native-model','owned_by':'basalt','status':{'value':'loaded'},'context_length':32768,'basalt':{'gpu_ids':[0],'kv':'int8'}}
    with patch.object(runtime,'_validate_config'), patch.object(runtime,'_plan',return_value=plan()), patch.object(runtime,'_spawn',return_value=process), patch.object(runtime,'_capture_process_identity'), patch.object(runtime,'_prepare_resource_guard',return_value=_fresh_guard()), patch.object(runtime,'_start_resource_guard'), patch.object(runtime,'_owns_listener',return_value=True), patch.object(runtime,'request_json',side_effect=[health,{'data':[model]}]), patch('local_ai_hub.basalt_runtime.terminate_tree',return_value=True):
        ready=runtime.start(timeout=10)
        assert ready.native_model=='native-pack' and ready.architecture=='qwen4exp'
        assert runtime.ready is ready
        runtime.close()
    assert runtime.ready is None and runtime._key is None


def test_start_cancelled_before_spawn():
    runtime=BasaltRuntime(config())
    with patch.object(runtime,'_validate_config'), patch.object(runtime,'_spawn') as spawn:
        with pytest.raises(InterruptedError):runtime.start(cancelled=lambda:True)
        spawn.assert_not_called()


@pytest.mark.parametrize("images,modalities,passes", [(True,["text","image"],True),
    (False,["text","image"],False),(True,["text"],False),(None,["text","image"],False),
    (True,["text","video"],False)])
def test_vision_start_requires_both_native_image_fields(images,modalities,passes):
    from dataclasses import replace
    runtime=BasaltRuntime(replace(config(),vision=True));process=Mock(pid=321);process.poll.return_value=None
    health={"service":"basalt","model":"native-model","loaded":True,"api_key":True,"max_context":32768,"images":images}
    model={"id":"native-model","owned_by":"basalt","status":{"value":"loaded"},"context_length":32768,"basalt":{"gpu_ids":[0],"kv":"int8"},"architecture":{"input_modalities":modalities}}
    with patch.object(runtime,"_validate_config"), patch.object(runtime,"_plan",return_value=plan()), patch.object(runtime,"_spawn",return_value=process), patch.object(runtime,"_capture_process_identity"), patch.object(runtime,"_prepare_resource_guard",return_value=_fresh_guard()), patch.object(runtime,"_start_resource_guard"), patch.object(runtime,"_owns_listener",return_value=True), patch.object(runtime,"request_json",side_effect=[health,{"data":[model]}]), patch("local_ai_hub.basalt_runtime.terminate_tree",return_value=True):
        if passes:
            assert runtime.start(timeout=10).health["images"] is True
            runtime.close()
        else:
            with pytest.raises(RuntimeError,match="reason=native_image_capability_unverified"):
                runtime.start(timeout=10)
        assert runtime.ready is None


def test_owned_resource_guard_violation_only_closes_owned_handle():
    runtime=BasaltRuntime(config())
    process=Mock(pid=77);process.poll.return_value=None
    runtime._process=process;runtime._process_created_at=100.0
    guard=Mock();guard.check.return_value="owned_ram_cap_exceeded"
    with patch('local_ai_hub.basalt_runtime.terminate_tree',return_value=True) as kill:
        runtime._start_resource_guard(guard)
        until=time.monotonic()+2
        while runtime._process is not None and time.monotonic()<until:
            time.sleep(.01)
        assert runtime._process is None and runtime.resource_guard_reason=="owned_ram_cap_exceeded"
        assert runtime.ready is None
        kill.assert_called_once_with(77,process_handle=process,grace_seconds=3)
        guard.check.assert_called_once_with((77,100.0))


def test_resource_guard_prevents_native_load_if_reserve_missing():
    from local_ai_hub.basalt_resource_guard import ResourceSample
    runtime=BasaltRuntime(config())
    stamp=time.monotonic()
    baseline=ResourceSample(0,"GPU-test",1*GIB,15*GIB,16*GIB,0,512*1024**2-1,20*GIB,stamp,oldest_observation_at=stamp)
    with patch('local_ai_hub.basalt_runtime.sample_resources',return_value=baseline):
        with pytest.raises(RuntimeError,match="system_physical_ram_reserve_low"):
            runtime._prepare_resource_guard()
        assert runtime.resource_guard_reason=="system_physical_ram_reserve_low"


def test_native_config_fits_answer_to_actual_tokenized_remaining_context():
    entry = BasaltRuntime(config())._entry()
    assert entry["fit-max-tokens"] is True
    assert entry["max-context"] == 32768


@pytest.mark.parametrize("architecture,kv,ple_mode,vision", [
    ("qwen4exp", "int8", "direct", False), ("gemma4", "fp8", "", True),
    ("gemma4", "fp16", "", False),
])
def test_native_plan_replays_only_reported_ple_and_explicit_vision(tmp_path, architecture, kv, ple_mode, vision):
    import json
    from dataclasses import replace
    from types import SimpleNamespace
    native = plan()
    native.update(arch=architecture, kv={"supported": ["fp16", kv]})
    native["memory"]["kv"] = kv
    native["memory"]["host"]["ple_mode"] = ple_mode
    runtime = BasaltRuntime(replace(config(), kv=kv, vision=vision))
    args_seen = []
    def fake_spawn(args, output):
        args_seen.extend(args)
        output.write(json.dumps(native).encode())
        return SimpleNamespace(poll=lambda: 0, returncode=0)
    with patch.object(runtime, "_spawn", side_effect=fake_spawn), patch(
            "local_ai_hub.basalt_runtime.psutil.virtual_memory", return_value=SimpleNamespace(available=20*GIB)):
        verified = runtime._plan(tmp_path, time.monotonic()+1, None)
    assert "--ple-io" not in args_seen
    assert args_seen[args_seen.index("--kv")+1] == kv
    if vision:
        assert args_seen[args_seen.index("--vision")+1] == "dynamic"
    else:
        assert "--vision" not in args_seen
    entry = runtime._entry(verified)
    assert entry["kv"] == kv and entry["vision"] == ("dynamic" if vision else "off")
    assert entry.get("ple-io") == (ple_mode or None)
    assert "ple-io" not in runtime._entry()


def test_native_plan_rejects_kv_not_in_advertised_supported_modes():
    native = plan()
    native.update(arch="gemma4", kv={"supported": ["fp16", "fp8"]})
    with pytest.raises(RuntimeError, match="KV mode unsupported"):
        validate_plan(native, config(), 20*GIB)


def test_resident_capacity_verifies_recent_owned_guard_and_hard_floors():
    from dataclasses import replace
    from threading import Event
    from types import SimpleNamespace
    from local_ai_hub.basalt_resource_guard import ResourceGuard, ResourceSample
    runtime = BasaltRuntime(config())
    stamp = time.monotonic()-1
    baseline = ResourceSample(0, "gpu", 500*MIB, 15803*MIB, 16303*MIB, 0, 20*GIB, 20*GIB,
                              stamp, oldest_observation_at=stamp)
    guard = ResourceGuard(baseline, ram_cap_bytes=10*GIB, vram_cap_bytes=16*GIB,
                          physical_ram_reserve_bytes=512*MIB, commit_reserve_bytes=6*GIB,
                          vram_reserve_bytes=2*GIB)
    stamp = time.monotonic()
    sample = replace(baseline, vram_used_bytes=13792*MIB, vram_free_bytes=2204*MIB,
                     owned_rss_bytes=7*GIB, physical_available_bytes=10*GIB,
                     commit_available_bytes=15*GIB, sampled_at=stamp, oldest_observation_at=stamp)
    runtime._process = Mock(pid=123); runtime._process.poll.return_value = None
    runtime._process_created_at = 1.0; runtime._guard_stop = Event()
    runtime._ready = SimpleNamespace(context=32768)
    runtime._resource_guard = guard
    assert not runtime.resident_capacity_available(4096)  # cold baseline
    guard.last_sample = sample
    assert runtime.resident_capacity_available(4096)
    assert not runtime.resident_capacity_available(65536)
    for changes in (dict(vram_free_bytes=2047*MIB), dict(physical_available_bytes=512*MIB-1),
                    dict(commit_available_bytes=6*GIB-1), dict(owned_rss_bytes=10*GIB+1),
                    dict(gpu_uuid="foreign"), dict(sampled_at=stamp-4, oldest_observation_at=stamp-4)):
        guard.last_sample = replace(sample, **changes)
        assert not runtime.resident_capacity_available(4096), changes
    guard.last_sample = sample; guard.last_error = "telemetry unavailable"
    assert not runtime.resident_capacity_available(4096)
    assert runtime.resident_capacity_diagnostic(4096)["reason"] == "native_guard_telemetry_unavailable"
    guard.last_error = None; guard.last_sample = replace(sample, vram_free_bytes=2047*MIB)
    proof = runtime.resident_capacity_diagnostic(4096)
    assert proof["reason"] == "device_vram_reserve_low"
    assert proof["native_vram_free_bytes"] == 2047*MIB and proof["native_vram_reserve_bytes"] == 2048*MIB


@pytest.mark.parametrize("failure,stage,reason", [
    ("planner", "native_plan", "native_plan_failed"),
    ("launch", "native_launch", "os_error"),
    ("exit", "native_readiness", "owned_server_exited"),
    ("identity", "native_readiness", "native_identity_mismatch"),
    ("guard_exit", "native_readiness", "owned_ram_cap_exceeded"),
])
def test_preparation_failure_reports_fixed_stage_without_raw_details(failure, stage, reason):
    from contextlib import ExitStack
    runtime = BasaltRuntime(config())
    process = Mock(pid=321, _local_ai_job_handle=None)
    process.poll.return_value = None
    planner = Mock(returncode=1, _local_ai_job_handle=None)
    planner.poll.return_value = 1
    health = {"service":"basalt","model":"native-model","loaded":True,"api_key":True,"max_context":32768}
    model = {"id":"wrong-model","owned_by":"basalt","status":{"value":"loaded"},
             "context_length":32768,"basalt":{"gpu_ids":[0],"kv":"int8"}}
    with ExitStack() as stack:
        stack.enter_context(patch.object(runtime, "_validate_config"))
        if failure != "planner":
            stack.enter_context(patch.object(runtime, "_plan", return_value=plan()))
        if failure == "launch":
            spawn = stack.enter_context(patch.object(runtime, "_spawn", side_effect=OSError("secret-path credential")))
        else:
            if failure in {"exit", "guard_exit"}:
                process.poll.return_value = 1
            spawn = stack.enter_context(patch.object(runtime, "_spawn", return_value=planner if failure == "planner" else process))
        stack.enter_context(patch.object(runtime, "_capture_process_identity"))
        stack.enter_context(patch.object(runtime, "_prepare_resource_guard", return_value=_fresh_guard()))
        def start_guard(_):
            if failure == "guard_exit":
                runtime._guard_reason = "owned_ram_cap_exceeded"
                runtime._guard_failed.set()
        stack.enter_context(patch.object(runtime, "_start_resource_guard", side_effect=start_guard))
        stack.enter_context(patch.object(runtime, "_owns_listener", return_value=True))
        stack.enter_context(patch.object(runtime, "request_json", side_effect=[health,{"data":[model]}]))
        stack.enter_context(patch("local_ai_hub.basalt_runtime.terminate_tree", return_value=True))
        with pytest.raises(RuntimeError) as caught:
            runtime.start(timeout=10)
        assert f"stage={stage}" in str(caught.value)
        assert f"reason={reason}" in str(caught.value)
        assert "secret-path" not in str(caught.value) and "credential" not in str(caught.value)
        assert runtime.ready is None and runtime._process is None and runtime._temp is None
        assert spawn.call_count == 1


def test_preparation_resource_admission_reports_reserve_failure_without_launch():
    from local_ai_hub.basalt_resource_guard import ResourceSample
    runtime = BasaltRuntime(config())
    stamp=time.monotonic()
    sample = ResourceSample(0,"GPU-test",GIB,15*GIB,16*GIB,0,512*MIB-1,20*GIB,stamp,oldest_observation_at=stamp)
    with patch.object(runtime,"_validate_config"), patch.object(runtime,"_plan",return_value=plan()), patch(
            "local_ai_hub.basalt_runtime.sample_resources",return_value=sample), patch.object(runtime,"_spawn") as spawn:
        with pytest.raises(RuntimeError, match="stage=resource_admission reason=system_physical_ram_reserve_low"):
            runtime.start(timeout=10)
        spawn.assert_not_called()
        assert runtime.ready is None and runtime._temp is None

def test_explicit_prefill_passes_same_native_plan_and_launch_entry(tmp_path):
    import json
    from dataclasses import replace
    from types import SimpleNamespace
    runtime = BasaltRuntime(replace(config(), prefill_chunk_tokens=4096))
    args_seen = []
    def fake_spawn(args, output):
        args_seen.extend(args)
        output.write(json.dumps(plan()).encode())
        return SimpleNamespace(poll=lambda: 0, returncode=0)
    with patch.object(runtime, '_spawn', side_effect=fake_spawn), patch(
            'local_ai_hub.basalt_runtime.psutil.virtual_memory', return_value=SimpleNamespace(available=20*GIB)):
        verified = runtime._plan(tmp_path, time.monotonic()+1, None)
    assert args_seen.count('--prefill') == 1 and args_seen[args_seen.index('--prefill')+1] == '4096'
    assert runtime._entry(verified)['prefill'] == runtime._entry()['prefill'] == 4096
    assert 'prefill' not in BasaltRuntime(config())._entry()


@pytest.mark.parametrize('observed', ['exact', 'wrong', 'missing', 'foreign', 'multiple'])
def test_explicit_prefill_requires_exact_owned_engine_child(observed):
    from dataclasses import replace
    runtime = BasaltRuntime(replace(config(), prefill_chunk_tokens=4096))
    runtime._process = Mock(pid=77, poll=lambda: None)
    runtime._process_created_at = 100.0
    root = Mock(pid=77)
    child = Mock(pid=88, create_time=lambda: 101.0, is_running=lambda: True,
                 exe=lambda: str(runtime.config.executable))
    args = [str(runtime.config.executable), '--serve', '--model', str(runtime.config.pack)]
    if observed != 'missing': args += ['--prefill', '2048' if observed == 'wrong' else '4096']
    if observed == 'foreign': args[3] = 'foreign.basalt'
    child.cmdline.return_value = args
    root.children.return_value = [child, child] if observed == 'multiple' else [child]
    with patch.object(runtime, '_owns_listener', return_value=True), patch('local_ai_hub.basalt_runtime.psutil.Process', return_value=root):
        if observed == 'exact': runtime._verify_native_prefill()
        else:
            with pytest.raises((RuntimeError, ValueError), match='prefill|argument'):
                runtime._verify_native_prefill()

@pytest.mark.parametrize("transition", ["before_open", "inside_open_owner", "inside_open_authority"])
def test_stream_preserves_captured_preproof_owner_until_transport_send(transition):
    from contextlib import contextmanager
    from types import SimpleNamespace
    runtime = BasaltRuntime(config())
    runtime._ready = SimpleNamespace(alias="native-model")
    runtime._process = Mock()
    runtime._process.poll.return_value = None
    runtime._process_created_at = 100.0
    runtime._port = 32001
    runtime._key = "fixture"
    original_owner = runtime._stream_owner()
    authority = True
    entered = []
    sent = []
    if transition == "before_open":
        runtime._process_created_at = 101.0

    @contextmanager
    def fake_open(request, deadline, should_stop, before_send, on_dispatch):
        nonlocal authority
        entered.append(True)
        if transition == "inside_open_owner":
            runtime._process_created_at = 101.0
        if transition == "inside_open_authority":
            authority = False
        before_send(request.full_url, ("127.0.0.1", 32001))
        sent.append(True)
        if on_dispatch:
            on_dispatch(time.monotonic())
        yield Mock()

    with patch.object(runtime, "_owns_listener", return_value=True), patch(
        "local_ai_hub.basalt_runtime._open_interruptible_response", fake_open
    ):
        with pytest.raises(RuntimeError, match="route identity changed"):
            with runtime.open_stream("/v1/chat/completions", {"model": "native-model"},
                                     deadline=time.monotonic()+1, expected_owner=original_owner,
                                     authority_guard=lambda: authority,
                                     on_dispatch=lambda _: pytest.fail("stale dispatch")):
                pytest.fail("stale stream opened")
    assert not sent
    assert len(entered) == (0 if transition == "before_open" else 1)

def test_provider_reports_transport_owner_replacement_as_known_unsent():
    from contextlib import contextmanager
    from types import SimpleNamespace
    from local_ai_hub.basalt_provider import BasaltProvider, BasaltRoute

    runtime = BasaltRuntime(config())
    runtime._ready = SimpleNamespace(alias="native-model")
    runtime._process = Mock()
    runtime._process.poll.return_value = None
    runtime._process_created_at = 100.0
    runtime._port = 32001
    runtime._key = "fixture"
    provider = BasaltProvider(BasaltRoute("ordinary", runtime.config), runtime=runtime)

    @contextmanager
    def fake_open(request, deadline, should_stop, before_send, on_dispatch):
        runtime._process_created_at = 101.0
        before_send(request.full_url, ("127.0.0.1", 32001))
        pytest.fail("stale worker request reached send")
        yield Mock()

    with patch.object(runtime, "_owns_listener", return_value=True), patch(
        "local_ai_hub.basalt_runtime._open_interruptible_response", fake_open
    ):
        result = provider.request_stream("/api/generate", {"model":"ordinary", "prompt":"fixture"},
                                         deadline=time.monotonic()+1,
                                         on_dispatch=lambda _: pytest.fail("stale dispatch"))
    assert result["error_code"] == "model_identity_changed"
    assert result["operation_not_started"] and result["request_not_sent"]
    assert result["outcome_unknown"] is False and result["retryable"] is False


def test_start_resource_commit_refusal_before_spawn_is_known_not_started():
    runtime = BasaltRuntime(config())
    refusal = RuntimeError("Basalt resource admission: system_commit_reserve_low")
    with patch.object(runtime, "_validate_config"), patch.object(runtime, "_plan", return_value=plan()), \
            patch.object(runtime, "_prepare_resource_guard", side_effect=refusal), \
            patch.object(runtime, "_spawn") as spawn:
        with pytest.raises(RuntimeError) as raised:
            runtime.start(timeout=10)
        spawn.assert_not_called()
    assert raised.value.preparation_stage == "resource_admission"
    assert raised.value.preparation_reason == "system_commit_reserve_low"
    assert raised.value.operation_not_started is True


def test_start_readiness_commit_failure_keeps_uncertain_outcome():
    runtime = BasaltRuntime(config())
    process = Mock(pid=321)
    process.poll.return_value = None
    with patch.object(runtime, "_validate_config"), patch.object(runtime, "_plan", return_value=plan()), \
            patch.object(runtime, "_prepare_resource_guard", return_value=_fresh_guard()), \
            patch.object(runtime, "_spawn", return_value=process) as spawn, \
            patch.object(runtime, "_capture_process_identity"), patch.object(runtime, "_start_resource_guard"), \
            patch.object(runtime, "_check_resource_guard", side_effect=RuntimeError(
                "Basalt resource guard: system_commit_reserve_low")), \
            patch("local_ai_hub.basalt_runtime.terminate_tree", return_value=True):
        with pytest.raises(RuntimeError) as raised:
            runtime.start(timeout=10)
        spawn.assert_called_once()
    assert raised.value.preparation_stage == "native_readiness"
    assert raised.value.preparation_reason == "system_commit_reserve_low"
    assert not getattr(raised.value, "operation_not_started", False)
