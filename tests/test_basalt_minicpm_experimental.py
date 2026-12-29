import hashlib
import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import struct
import time
from types import SimpleNamespace

import pytest
from local_ai_hub import basalt_identity as ident
from local_ai_hub.basalt_profiles import MINICPM_MODEL, MINICPM_PROFILE, MINICPM_REVISION, MINICPM_QUANTIZATION
from local_ai_hub.basalt_provider import BasaltRoute, BasaltProvider, BasaltProviderRouter
from local_ai_hub.basalt_routes import configured_basalt_routes
from local_ai_hub.basalt_runtime import BasaltConfig, BasaltRuntime, GIB, MIB, validate_plan
from local_ai_hub.basalt_transport import build_chat_payload
from local_ai_hub.model_policy import ModelExecutionPolicy


def digest(value):
    return hashlib.sha256(value).hexdigest()


@pytest.fixture
def pinned_mini(tmp_path, monkeypatch, request):
    # Deliberately tiny synthetic pack and renderer. Production pins remain
    # exact; only this fixture substitutes their verified identities.
    root = tmp_path / 'fork'
    exe = root / 'bin' / 'basalt.exe'
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b'engine')
    py = tmp_path / 'python.exe'
    py.write_bytes(b'python')
    cuda = tmp_path / 'cuda' / 'bin'
    (cuda / 'x64').mkdir(parents=True)
    for dll in ('cublas64_13.dll', 'cublasLt64_13.dll', 'cudart64_13.dll'):
        (cuda / 'x64' / dll).write_bytes(b'dll')
    source = {'serve/models/minicpm5.py': b'encoder', 'serve/server.py': b'server',
              'pyproject.toml': b'project', 'uv.lock': b'lock'}
    for index in range(4, getattr(request, 'param', 4)):
        source[f'serve/fixture/f_{index:03d}.py'] = f'fixture_{index}'.encode()
    for path, data in source.items():
        p = root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    pack = tmp_path / 'model.basalt'
    data = {'meta': json.dumps({'gguf_kv': {'general.architecture': 'minicpm5', 'tokenizer.ggml.pre': 'minicpm5'}}).encode(),
            'tokenizer/vocab.json': b'{"a":1}', 'tokenizer/chat_template.jinja': b'{{ fixture }}'}
    with pack.open('wb') as f:
        table = []
        for idx, (name, raw) in enumerate(data.items()):
            offset = (idx + 1) * (2 << 20)
            f.seek(offset)
            f.write(raw)
            table.append(struct.pack('<64sQQ32sB15s', name.encode(), offset, len(raw), hashlib.sha256(raw).digest(), 0, b'\0'*15))
        end = f.tell()
        f.seek(0)
        f.write(struct.pack('<8sIIQBB6s32s', b'BASALTMF', 2, len(table), end, 0, 0, b'\0'*6, b'\0'*32) + b''.join(table))
    pins = dict(MINICPM_PACK_SHA=digest(pack.read_bytes()), MINICPM_ENGINE_SHA=digest(exe.read_bytes()),
                MINICPM_META_SHA=digest(data['meta']), MINICPM_TEMPLATE_SHA=digest(data['tokenizer/chat_template.jinja']),
                MINICPM_RENDERER_COUNT=len(source), MINICPM_RENDERER_SHA=ident._hash({k:digest(v) for k,v in source.items()}))
    for name,value in pins.items():
        monkeypatch.setattr(ident, name, value)
    proof = ident.prepare_basalt_identity_receipt(pack, exe, runtime_version=MINICPM_REVISION, native_profile=MINICPM_PROFILE)
    receipt = tmp_path / 'proof.json'
    receipt.write_text(json.dumps(proof), encoding='utf-8')
    cfg = BasaltConfig(exe, py, pack, 'mini', context=32768, kv='fp16', spec=8, resident_budget_gib=None,
                       cuda_dll_dir=cuda, vram_cap_bytes=12*GIB, native_profile=MINICPM_PROFILE)
    return cfg, proof, receipt


def test_exact_experimental_identity_is_bound_to_source_and_not_stable(pinned_mini, monkeypatch):
    cfg, proof, receipt = pinned_mini
    assert proof['metadata']['quantization'] == MINICPM_QUANTIZATION
    assert proof['template_digest'] != proof['metadata']['embedded_template_digest']
    assert ident.valid_minicpm_identity_proof(cfg, proof)
    with pytest.raises(ValueError, match='effective chat template'):
        ident.prepare_basalt_identity_receipt(cfg.pack, cfg.executable, runtime_version='0.11.0')
    with pytest.raises(ValueError, match='revision'):
        ident.prepare_basalt_identity_receipt(cfg.pack, cfg.executable, runtime_version='0.11.0', native_profile=MINICPM_PROFILE)
    assert not ident.valid_minicpm_identity_proof(cfg, {**proof, 'runtime_version': '0.11.0'})
    assert not ident.valid_minicpm_identity_proof(cfg, {**proof, 'template_digest': '0'*64})
    monkeypatch.setattr(ident, 'verify_basalt_file', lambda *a, **k: pytest.fail('hot artifact hash'))
    root = cfg.executable.parent.parent
    extra = root/'serve'/'extra.py'
    extra.write_text('unexpected')
    assert not ident.valid_minicpm_identity_proof(cfg, proof)
    extra.unlink()
    assert ident.valid_minicpm_identity_proof(cfg, proof)
    (root/'serve'/'models'/'minicpm5.py').write_text('changed')
    assert not ident.valid_minicpm_identity_proof(cfg, proof)
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt), runtime=SimpleNamespace(ready=None))
    with pytest.raises(ValueError, match='identity proof invalid'):
        provider.prepare(MINICPM_MODEL, deadline=time.monotonic()+1, should_stop=None,
                         admit=lambda: pytest.fail('stale fork must be rejected before load'))


def config(cfg, receipt):
    return {'basalt': {'enabled': True, 'python': str(cfg.python), 'kv': 'nvfp4', 'context_tokens': 131072,
            'allow_tools': True, 'allow_images': True, 'resident_budget_gib': 5, 'vram_cap_bytes': 13*GIB,
            'models': {'basalt:qwen': {'pack': str(cfg.pack), 'alias':'qwen', 'executable':str(cfg.executable)},
                       MINICPM_MODEL: {'native_profile': MINICPM_PROFILE, 'pack': str(cfg.pack), 'alias': cfg.alias,
                           'executable': str(cfg.executable), 'cuda_dll_dir': str(cfg.cuda_dll_dir), 'identity_proof':str(receipt)}}}}


def test_explicit_mini_route_does_not_inherit_stable_settings_or_promote_specialists(pinned_mini, monkeypatch):
    cfg, proof, receipt = pinned_mini
    settings = config(cfg, receipt)
    monkeypatch.setattr('local_ai_hub.basalt_provider.detect_hardware', lambda *a, **k: {'basalt': {'compatible': True, 'candidate': True}})
    routes = configured_basalt_routes(settings)
    assert routes[MINICPM_MODEL]['resident_budget_gib'] is None
    assert routes[MINICPM_MODEL]['context_tokens'] == 32768 and routes[MINICPM_MODEL]['kv'] == 'fp16'
    assert not routes[MINICPM_MODEL]['allow_tools'] and not routes[MINICPM_MODEL]['allow_images']
    assert routes['basalt:qwen']['kv'] == 'nvfp4' and routes['basalt:qwen']['resident_budget_gib'] == 5
    router = BasaltProviderRouter.from_config(settings)
    assert router.route_for_model(MINICPM_MODEL).native == cfg
    assert router.native_admission_valid(MINICPM_MODEL)
    assert router.route_for_model('basalt:qwen').native.context == 131072
    for key, value in [('context_tokens',262144),('kv','int8'),('allow_tools',True),('allow_images',True),
                       ('native_profile','stable'),('placement_mode','ram-only'),('resident_budget_gib',3),('suffix_draft',8)]:
        entry = settings['basalt']['models'][MINICPM_MODEL]
        old = entry.get(key)
        entry[key] = value
        assert MINICPM_MODEL not in configured_basalt_routes(settings)
        with pytest.raises(ValueError, match='experimental'):
            BasaltProviderRouter.from_config(settings)
        if old is None: del entry[key]
        else: entry[key] = old


def test_exact_mini_native_flags_and_full_host_budget(pinned_mini):
    cfg, _, _ = pinned_mini
    rt = BasaltRuntime(cfg)
    rt._validate_config()
    assert rt._entry() == {'model': str(cfg.pack), 'alias': cfg.alias, 'gpu': 0, 'kv': 'fp16', 'max-context': 32768,
                          'ram-reserve-mib': 6144, 'vram-reserve-mib': 2560, 'prompt-cache': 0, 'spec': 8,
                          'stall-seconds': 120, 'suffix-draft': 0}
    env = rt._environment()
    assert env['PYTHONPATH'] == str(cfg.executable.parent.parent) and env['CUDA_PATH'] == str(cfg.cuda_dll_dir.parent)
    plan = {'model':'native','arch':'minicpm5','spec':8,'cards':[{'visible':0,'smi':0}],
            'memory': {'verdict':'fits','context':32768,'kv':'fp16','cards':[{'device':0, 'used':11*GIB,'free':15*GIB}],
                       'host': {'expert_bytes':0,'pinned':500*MIB,'pageable':50*MIB,'ple':0,'available':20*GIB}}}
    validate_plan(plan,cfg,20*GIB)
    plan['memory']['host']['expert_bytes'] = 10*GIB
    with pytest.raises(RuntimeError,match='RAM cap exceeded'):
        validate_plan(plan,cfg,20*GIB)
    with pytest.raises(ValueError,match='Unqualified'):
        BasaltRuntime(replace(cfg, resident_budget_gib=3))._validate_config()


def test_native_plan_reserve_matches_actual_entry_for_all_mini_contexts(pinned_mini):
    cfg, _, _ = pinned_mini
    for context, reserve in ((32768, 2560), (65536, 3072), (131072, 3072)):
        current = replace(cfg, context=context)
        assert BasaltRuntime(current)._entry()['vram-reserve-mib'] == reserve
        card = {'device': 0, 'used': 11*GIB, 'free': 11*GIB+reserve*MIB}
        plan = {'model': 'native', 'arch': 'minicpm5', 'spec': 8, 'cards': [{'visible': 0, 'smi': 0}],
                'memory': {'verdict': 'fits', 'context': context, 'kv': 'fp16', 'cards': [card],
                           'host': {'expert_bytes': 0, 'pinned': 500*MIB, 'pageable': 50*MIB, 'ple': 0,
                                    'available': 20*GIB}}}
        validate_plan(plan, current, 20*GIB)
        card['free'] -= 1
        with pytest.raises(RuntimeError, match='VRAM budget/reserve exceeded'):
            validate_plan(plan, current, 20*GIB)
        # Stable provider keeps its separately configured reserve.
        stable = replace(current, native_profile='stable', vram_reserve_mib=2048)
        plan['arch'] = 'gemma4'
        card['free'] = 11*GIB+2048*MIB
        validate_plan(plan, stable, 20*GIB)
        card['free'] -= 1
        with pytest.raises(RuntimeError, match='VRAM budget/reserve exceeded'):
            validate_plan(plan, stable, 20*GIB)


@pytest.mark.parametrize('bad',[{'format':'json'},{'response_format':{'type':'json_object'}},{'tools':[{}]},
                                {'images':['YQ==']},{'think':'high'},{'reasoning_effort':'high'},
                                {'thinking_budget_tokens':128},{'options':{'num_ctx':65536}}])
def test_mini_plain_text_only_no_numeric_reasoning(bad):
    with pytest.raises(ValueError):
        build_chat_payload('/api/generate',{'prompt':'x',**bad},'mini',context=32768,native_profile=MINICPM_PROFILE,
                           allow_tools=True,allow_images=True)


def test_mini_managed_policy_and_provider_transport(pinned_mini):
    cfg, _, receipt = pinned_mini
    settings = config(cfg, receipt)
    settings['model_policy'] = {'fast': {'reasoning_effort':'high','thinking_budget_tokens':128}}
    policy = ModelExecutionPolicy(settings)
    assert policy._configured_runtime_context_limit(MINICPM_MODEL) == 32768
    payload, profile = policy.apply_payload(MINICPM_MODEL,{'prompt':'fixture'}, task_strategy='fast', vram_free_mb=16000,
                                              host_memory_free_mb=20000, fixed_resident_context_tokens=32768)
    assert payload['think'] is True and profile.think and profile.reasoning_effort == 'auto'
    assert 'reasoning_effort' not in payload and 'thinking_budget_tokens' not in payload
    calls = []
    class Native:
        ready = SimpleNamespace(alias=cfg.alias, context=32768)
        @contextmanager
        def open_stream(self, path, body, **kwargs):
            calls.append(body)
            kwargs['on_dispatch'](time.monotonic())
            yield ['data: '+json.dumps({'model':cfg.alias,'choices':[{'delta':{'content':'ok'},'finish_reason':'stop'}]}),
                   'data: '+json.dumps({'model':cfg.alias,'choices':[],'usage':{'prompt_tokens':3,'completion_tokens':1}}),
                   'data: [DONE]']
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL,cfg,identity_proof=receipt),runtime=Native())
    provider._loaded_proof_binding = (provider.runtime.ready, provider._proof_identity(provider._read_identity_proof()))
    request = {**payload,'model':MINICPM_MODEL}
    result=provider.request_stream('/api/generate',request,deadline=time.monotonic()+1)
    assert result['done'] and result['response']=='ok'
    assert calls[0]['enable_thinking'] is True and calls[0]['reasoning_budget_tokens']==-1 and 'reasoning_effort' not in calls[0]
    result=provider.request_stream('/api/generate',{**request,'think':False},deadline=time.monotonic()+1)
    assert result['done'] and calls[1]['enable_thinking'] is False and calls[1]['reasoning_budget_tokens']==0
    assert provider.request_stream('/api/generate',{**request,'reasoning_effort':'high'},deadline=time.monotonic()+1)['request_not_sent']
    assert len(calls)==2


def test_mini_native_readiness_exact_and_effective_identity(pinned_mini, monkeypatch):
    cfg, proof, receipt = pinned_mini
    ready = SimpleNamespace(alias=cfg.alias, architecture='minicpm5', context=cfg.context, gpu_index=cfg.gpu_index,
        native_model='fixture', health={'loaded':True,'model':cfg.alias,'images':False,'service':'basalt','api_key':True,'max_context':cfg.context},
        model={'id':cfg.alias,'owned_by':'basalt','status':{'value':'loaded'},'context_length':cfg.context,
               'basalt':{'gpu_ids':[0],'kv':cfg.kv},'architecture':{'input_modalities':['text'],'output_modalities':['text']},
               'reasoning':{'supported_efforts':['none'],'default_effort':None}},
        plan={'arch':'minicpm5','model':'fixture','spec':cfg.spec,'memory':{'context':cfg.context,'kv':cfg.kv},
              'cards':[{'smi':cfg.gpu_index,'name':'fixture GPU'}]})
    route = BasaltRoute(MINICPM_MODEL,cfg)
    observed = ident.observe_basalt_identity(route,ready,proof)
    assert observed['identity_verified'] and not observed['physical_qualification']
    assert observed['provider_settings']['placement_mode']=='automatic'
    assert observed['provider_settings']['thinking_mode']=='boolean'
    assert observed['provider_settings']['suffix_draft']==0
    # Native context affects its actual startup reserve; the identity must use
    # precisely the same policy as the executable entry and preserve its hash.
    for context, reserve in ((32768, 2560), (65536, 3072), (131072, 3072)):
        current_cfg = replace(cfg, context=context)
        current_ready = SimpleNamespace(**{
            **vars(ready), 'context': context,
            'model': {**ready.model, 'context_length': context},
            'health': {**ready.health, 'max_context': context},
            'plan': {**ready.plan, 'memory': {**ready.plan['memory'], 'context': context}},
        })
        current = ident.observe_basalt_identity(BasaltRoute(MINICPM_MODEL, current_cfg), current_ready, proof)
        assert current and current['identity_verified']
        assert current['provider_settings']['native_vram_reserve_mib'] == BasaltRuntime(current_cfg)._entry()['vram-reserve-mib'] == reserve
        assert current['provider_settings_hash'] == ident._hash(current['provider_settings'])
        assert (current['provider_settings_hash'] == observed['provider_settings_hash']) is (context == cfg.context)
    assert ident.observe_basalt_identity(BasaltRoute(MINICPM_MODEL,replace(cfg,native_profile='stable')),ready,proof) is None
    ready.model['reasoning']['supported_efforts'] = ['low','high']
    assert ident.observe_basalt_identity(route,ready,proof) is None
    ready.model['reasoning']['supported_efforts'] = ['none']
    scans = []
    original_names = ident._mini_renderer_names
    def names(root):
        scans.append(root)
        return original_names(root)
    monkeypatch.setattr(ident, '_mini_renderer_names', names)
    runtime = SimpleNamespace(ready=None, base_url='http://127.0.0.1:1234')
    runtime.start = lambda **kwargs: setattr(runtime, 'ready', ready)
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt), runtime=runtime)
    provider.prepare(MINICPM_MODEL, deadline=__import__('time').monotonic()+10,
                     should_stop=None, admit=lambda: {'state': 'admitted'})
    scans.clear()
    runtime.request_json = lambda *_args, **_kwargs: ready.health
    assert provider.execution_identity(MINICPM_MODEL)['identity_verified'] is True
    assert len(scans) == 1  # actual inventory's fresh renderer observation
    def inventory_after_tamper(*_args, **_kwargs):
        (cfg.executable.parent.parent / 'serve' / 'models' / 'minicpm5.py').write_bytes(b'tampered')
        return ready.health
    runtime.request_json = inventory_after_tamper
    assert provider.execution_identity(MINICPM_MODEL) is None
    assert len(scans) == 2  # still checks actual files after native inventory


def test_mini_native_dry_uses_exact_automatic_flags(pinned_mini, monkeypatch, tmp_path):
    cfg, _, _ = pinned_mini
    rt = BasaltRuntime(cfg)
    calls=[]
    plan={'model':'native','arch':'minicpm5','spec':8,'cards':[{'visible':0,'smi':0}],
          'memory': {'verdict':'fits','context':32768,'kv':'fp16','cards':[{'device':0,'used':11*GIB,'free':15*GIB}],
                     'host': {'expert_bytes':0,'pinned':500*MIB,'pageable':50*MIB,'ple':0,'available':20*GIB}}}
    def spawn(args, output):
        calls.append(args)
        output.write((json.dumps(plan)+'\n').encode())
        return SimpleNamespace(poll=lambda: 0, returncode=0)
    monkeypatch.setattr(rt,'_spawn',spawn)
    monkeypatch.setattr('local_ai_hub.basalt_runtime.psutil.virtual_memory',lambda:SimpleNamespace(available=20*GIB))
    assert rt._plan(tmp_path,time.monotonic()+1,None)==plan
    assert calls == [[str(cfg.executable),'--model',str(cfg.pack),'--serve','--gpu','0','--kv','fp16','--max-context','32768',
                      '--ram-reserve-mib','6144','--vram-reserve-mib','2560','--prompt-cache','0','--spec','8','--suffix-draft','0','--gpu-plan']]


def test_text_strategy_does_not_replace_native_identity_check():
    from local_ai_hub.ollama import OllamaRuntime
    from local_ai_hub.execution_admission import generation_boundary
    from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected
    runtime = object.__new__(OllamaRuntime)
    runtime.config={'_execution_manifest':{},'ollama':{'enabled':False},'llama_cpp':{}}
    runtime.timeout=20
    runtime.llama_cpp=None
    runtime.model_policy=ModelExecutionPolicy({})
    runtime.basalt=SimpleNamespace(supports=lambda model:model==MINICPM_MODEL,
        preparation_blocker=lambda model:None,
        ready_for_model=lambda model:True,
        inventory=lambda:pytest.fail('unsupported strategy must not unload'),
        request_stream=lambda *a,**k:{"response": "fixture", "done": True},
        native_admission_valid=lambda model:False)
    with pytest.raises(ModelPreparationAdmissionRejected,match='basalt_experimental_identity_missing'):
        runtime._prepare_model_with_basalt(MINICPM_MODEL,unload_others=True,post_unload_admission=None,should_stop=None,
                                           deadline=None,cpu_only=False,task_strategy='smart')
    with pytest.raises(ModelPreparationAdmissionRejected,match='basalt_experimental_identity_missing'):
        runtime._prepare_model_with_basalt(MINICPM_MODEL,unload_others=True,post_unload_admission=None,should_stop=None,
                                           deadline=None,cpu_only=False,task_strategy='fast')
    payload={'model':MINICPM_MODEL,'prompt':'text','options':{'num_ctx':4096,'num_predict':128}}
    with generation_boundary(runtime.config,'local',{'local_only':True,'advisory_model':MINICPM_MODEL}):
        result=runtime._request_stream_impl('/api/generate',payload,None,task_strategy='smart')
    assert result['response'] == 'fixture' and result['done']


def test_exact_experimental_id_never_falls_through_to_other_providers():
    from local_ai_hub.ollama import OllamaRuntime
    from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected
    runtime = object.__new__(OllamaRuntime)
    runtime.config={}
    runtime.timeout=20
    runtime.basalt=None
    runtime.llama_cpp=None
    with pytest.raises(ModelPreparationAdmissionRejected,match='basalt_experimental_route_unavailable'):
        runtime.prepare_model(MINICPM_MODEL)
    payload={'model':MINICPM_MODEL,'prompt':'fixture'}
    assert runtime._request_stream_impl('/api/generate',payload,None)['request_not_sent']
    runtime.basalt=SimpleNamespace(supports=lambda model:True)
    assert runtime._request_stream_impl('/api/generate',payload,None,force_ollama=True)['request_not_sent']

@pytest.mark.parametrize('context', [65536, 131072])
def test_explicit_mini_long_context_is_plain_text_not_native_output_fit(pinned_mini, monkeypatch, context):
    from local_ai_hub.model_policy import explicit_basalt_context_limit, explicit_mini_context_limit
    from local_ai_hub.execution_admission import _native_proxy_budget_config
    cfg, _, receipt = pinned_mini
    settings = config(cfg, receipt)
    settings['basalt']['models'][MINICPM_MODEL]['context_tokens'] = context
    monkeypatch.setattr('local_ai_hub.basalt_provider.detect_hardware', lambda *a, **k: {'basalt': {'compatible': True, 'candidate': True}})
    router = BasaltProviderRouter.from_config(settings)
    runtime = SimpleNamespace(basalt=router)
    route = router.route_for_model(MINICPM_MODEL)
    assert route.native.context == context and route.native.kv == 'fp16'
    assert explicit_basalt_context_limit(runtime, MINICPM_MODEL, context) is None
    assert explicit_mini_context_limit(runtime, MINICPM_MODEL, context) == context
    assert explicit_mini_context_limit(runtime, MINICPM_MODEL, None) is None
    rt = BasaltRuntime(route.native)
    rt._validate_config()
    assert rt._entry()['vram-reserve-mib'] == 3072 and 'fit-max-tokens' not in rt._entry()
    plan={'model':'native','arch':'minicpm5','spec':8,'cards':[{'visible':0,'smi':0}],
          'memory':{'verdict':'ram','context':context,'kv':'fp16','cards':[{'device':0,'used':11*GIB,'free':14*GIB}],
                    'host':{'expert_bytes':3*GIB,'pinned':500*MIB,'pageable':50*MIB,'ple':0,'available':20*GIB}}}
    validate_plan(plan, route.native, 20*GIB)
    plan['memory']['cards'][0]['free'] -= 1
    with pytest.raises(RuntimeError, match='VRAM budget'):
        validate_plan(plan, route.native, 20*GIB)
    settings['_explicit_model_execution_limits']={'generic': []}
    policy=ModelExecutionPolicy(settings)
    payload, profile=policy.apply_payload(MINICPM_MODEL, {'prompt':'fixture','options':{'num_ctx':context,'num_predict':2048}},
        role='proxy', input_tokens=context-8192, output_tokens=2048, vram_free_mb=16000, host_memory_free_mb=20000,
        explicit_plain_native_context_limit=context)
    assert profile.num_ctx == context and profile.prompt_budget_tokens >= context-8192
    assert payload['think'] is True and profile.reasoning_effort == 'auto'
    assert 'reasoning_effort' not in payload and payload['options']['num_predict'] == 2048
    assert policy.profile(MINICPM_MODEL, role='proxy', requested_ctx=context*2,
                          explicit_plain_native_context_limit=context).num_ctx == context
    with pytest.raises(ValueError, match='context cannot fit'):
        policy.profile(MINICPM_MODEL, role='proxy', requested_ctx=context, output_tokens=context,
                       explicit_plain_native_context_limit=context)
    settings['model_execution']={'generic': {'context_tokens':16384,'large_context_tokens':16384,'max_context_tokens':32768,'max_prompt_tokens':12000}}
    settings['_explicit_model_execution_limits']={'generic': ['max_context_tokens','max_prompt_tokens']}
    limited=ModelExecutionPolicy(settings).profile(MINICPM_MODEL,role='proxy',requested_ctx=context,
        explicit_plain_native_context_limit=context)
    assert limited.num_ctx==32768 and limited.prompt_budget_tokens<=12000
    del settings['_explicit_model_execution_limits']
    unknown=ModelExecutionPolicy(settings).profile(MINICPM_MODEL,role='proxy',requested_ctx=context,
        explicit_plain_native_context_limit=context)
    assert unknown.num_ctx==32768 and unknown.prompt_budget_tokens<=12000
    settings['execution_budget']={'limits':{'max_input_tokens_per_call':32768,'max_input_tokens':32768,'max_output_tokens':4096}}
    settings['_explicit_execution_budget_limits']=['max_input_tokens']
    adjusted=_native_proxy_budget_config(settings, runtime, {'model':MINICPM_MODEL,'options':{'num_ctx':context}})
    assert adjusted['execution_budget']['limits']=={'max_input_tokens_per_call':context,'max_input_tokens':32768,'max_output_tokens':4096}
    entry=settings['basalt']['models'][MINICPM_MODEL]
    for key,value in [('context_tokens',262144),('kv','int8'),('allow_tools',True),('allow_images',True)]:
        old=entry.get(key);entry[key]=value
        assert MINICPM_MODEL not in configured_basalt_routes(settings)
        if old is None:del entry[key]
        else:entry[key]=old


def test_model_execution_provenance_records_only_operator_caps(tmp_path):
    from local_ai_hub.config import load_config, runtime_override_path
    path=tmp_path/'config.toml'
    path.write_text('[local_ai_hub]\nconfig_schema_version=1\n[model_execution.generic]\nmax_context_tokens=32768\n', encoding='utf-8')
    runtime_override_path(path).write_text('[local_ai_hub]\nconfig_schema_version=1\n[model_execution.fast]\nmax_prompt_tokens=12000\n', encoding='utf-8')
    loaded=load_config(path,probe_hardware=False,include_capability_evidence=False)
    limits=loaded['_explicit_model_execution_limits']
    assert limits['generic']==['max_context_tokens'] and limits['fast']==['max_prompt_tokens']
    assert limits['smart']==[]

@pytest.mark.parametrize("pinned_mini", [346], indirect=True)
def test_real_inventory_identity_observation_once_and_fences_transition(pinned_mini, monkeypatch):
    cfg, proof, receipt = pinned_mini
    ready = SimpleNamespace(alias=cfg.alias, architecture='minicpm5', context=cfg.context, gpu_index=cfg.gpu_index,
        native_model='fixture', health={'loaded':True,'model':cfg.alias,'images':False,'service':'basalt','api_key':True,'max_context':cfg.context},
        model={'id':cfg.alias,'owned_by':'basalt','status':{'value':'loaded'},'context_length':cfg.context,
               'basalt':{'gpu_ids':[0],'kv':cfg.kv},'architecture':{'input_modalities':['text'],'output_modalities':['text']},
               'reasoning':{'supported_efforts':['none'],'default_effort':None}},
        plan={'arch':'minicpm5','model':'fixture','spec':cfg.spec,'memory':{'context':cfg.context,'kv':cfg.kv},
              'cards':[{'smi':cfg.gpu_index,'name':'fixture GPU'}]})
    runtime = SimpleNamespace(ready=ready, base_url="http://127.0.0.1:1234")
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt), runtime=runtime)
    provider._loaded_proof_binding = (ready, provider._proof_identity(proof))
    binding = provider._loaded_proof_binding
    counts = {"health":0, "proof_read":0, "renderer_scan":0, "file_receipts":0}
    original_names, original_receipt, original_read = ident._mini_renderer_names, ident.valid_basalt_file_receipt, provider._read_identity_proof
    def names(root):
        counts["renderer_scan"] += 1
        return original_names(root)
    def verified(*args, **kwargs):
        counts["file_receipts"] += 1
        return original_receipt(*args, **kwargs)
    def read():
        counts["proof_read"] += 1
        return original_read()
    def health(*args, **kwargs):
        counts["health"] += 1
        return ready.health
    monkeypatch.setattr(ident, "_mini_renderer_names", names)
    monkeypatch.setattr(ident, "valid_basalt_file_receipt", verified)
    monkeypatch.setattr(provider, "_read_identity_proof", read)
    runtime.request_json = health
    result = provider.execution_identity(MINICPM_MODEL)
    assert result and result["identity_verified"] and result["endpoint_url"] == runtime.base_url
    print("actual identity verification counts:", counts)
    assert counts == {"health":1, "proof_read":1, "renderer_scan":1, "file_receipts":348}
    public = provider.inventory()
    assert public["complete"] is True and public["models"][0]["digest"] == proof["pack"]["sha256"]
    assert "provider_settings" not in public["models"][0] and "renderer" not in public["models"][0]
    before = counts.copy()
    assert provider.execution_identity(MINICPM_MODEL, {"options":{"num_ctx":cfg.context+1}}) is None
    assert counts == before


@pytest.mark.parametrize("transition", ["ready", "binding", "endpoint", "after_verification", "runtime", "process", "router_provider"])
def test_real_inventory_rejects_mid_observation_worker_transition(pinned_mini, monkeypatch, transition):
    cfg, proof, receipt = pinned_mini
    ready = SimpleNamespace(alias=cfg.alias, architecture='minicpm5', context=cfg.context, gpu_index=cfg.gpu_index,
        native_model='fixture', health={'loaded':True,'model':cfg.alias,'images':False,'service':'basalt','api_key':True,'max_context':cfg.context},
        model={'id':cfg.alias,'owned_by':'basalt','status':{'value':'loaded'},'context_length':cfg.context,
               'basalt':{'gpu_ids':[0],'kv':cfg.kv},'architecture':{'input_modalities':['text'],'output_modalities':['text']},
               'reasoning':{'supported_efforts':['none'],'default_effort':None}},
        plan={'arch':'minicpm5','model':'fixture','spec':cfg.spec,'memory':{'context':cfg.context,'kv':cfg.kv},
              'cards':[{'smi':cfg.gpu_index,'name':'fixture GPU'}]})
    runtime = SimpleNamespace(ready=ready, base_url="http://127.0.0.1:1234")
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt), runtime=runtime)
    provider._loaded_proof_binding = (ready, provider._proof_identity(proof))
    binding = provider._loaded_proof_binding
    runtime._process = object()
    router = BasaltProviderRouter([provider])
    def health(*args, **kwargs):
        if transition == "ready":
            runtime.ready = SimpleNamespace(**vars(ready))
        elif transition == "binding":
            provider._loaded_proof_binding = tuple([ready, binding[1]])
        elif transition == "endpoint":
            runtime.base_url = "http://127.0.0.1:4321"
        elif transition == "runtime":
            provider.runtime = SimpleNamespace(**vars(runtime))
        elif transition == "process":
            runtime._process = object()
        elif transition == "router_provider":
            router._providers[MINICPM_MODEL] = BasaltProvider(provider.route, runtime=runtime)
        return ready.health
    runtime.request_json = health
    if transition == "after_verification":
        def changed(*args, **kwargs):
            actual = ident.observe_basalt_identity(*args, **kwargs)
            runtime.ready = SimpleNamespace(**vars(ready))
            return actual
        monkeypatch.setattr("local_ai_hub.basalt_provider.observe_basalt_identity", changed)
    assert router.execution_identity(MINICPM_MODEL) is None


@pytest.mark.parametrize("pinned_mini", [346], indirect=True)
def test_router_dispatch_uses_one_final_native_proof_after_occupancy(pinned_mini, monkeypatch):
    cfg, proof, receipt = pinned_mini
    ready = SimpleNamespace(alias=cfg.alias, architecture='minicpm5', context=cfg.context, gpu_index=cfg.gpu_index,
        native_model='fixture', health={'loaded':True,'model':cfg.alias,'images':False,'service':'basalt','api_key':True,'max_context':cfg.context},
        model={'id':cfg.alias,'owned_by':'basalt','status':{'value':'loaded'},'context_length':cfg.context,
               'basalt':{'gpu_ids':[0],'kv':cfg.kv},'architecture':{'input_modalities':['text'],'output_modalities':['text']},
               'reasoning':{'supported_efforts':['none'],'default_effort':None}},
        plan={'arch':'minicpm5','model':'fixture','spec':cfg.spec,'memory':{'context':cfg.context,'kv':cfg.kv},
              'cards':[{'smi':cfg.gpu_index,'name':'fixture GPU'}]})
    runtime = SimpleNamespace(ready=ready, base_url="http://127.0.0.1:1234")
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt), runtime=runtime)
    provider._loaded_proof_binding = (ready, provider._proof_identity(proof))
    router = BasaltProviderRouter([provider])
    counts = {"health":0, "proof_read":0, "renderer_scan":0, "file_receipts":0, "dispatch":0}
    original_names, original_receipt, original_read = ident._mini_renderer_names, ident.valid_basalt_file_receipt, provider._read_identity_proof
    def names(root):
        counts["renderer_scan"] += 1
        return original_names(root)
    def verified(*args, **kwargs):
        counts["file_receipts"] += 1
        return original_receipt(*args, **kwargs)
    def read():
        counts["proof_read"] += 1
        return original_read()
    def health(*args, **kwargs):
        counts["health"] += 1
        return ready.health
    @contextmanager
    def stream(path, body, **kwargs):
        counts["dispatch"] += 1
        kwargs["on_dispatch"](time.monotonic())
        yield ['data: '+json.dumps({'model':cfg.alias,'choices':[{'delta':{'content':'ok'},'finish_reason':'stop'}]}),
               'data: '+json.dumps({'model':cfg.alias,'choices':[],'usage':{'prompt_tokens':3,'completion_tokens':1}}),
               'data: [DONE]']
    monkeypatch.setattr(ident, "_mini_renderer_names", names)
    monkeypatch.setattr(ident, "valid_basalt_file_receipt", verified)
    monkeypatch.setattr(provider, "_read_identity_proof", read)
    runtime.request_json = health
    runtime.open_stream = stream
    result = router.request_stream("/api/generate", {"model":MINICPM_MODEL,"prompt":"fixture"},
                                   deadline=time.monotonic()+2)
    assert result["done"] and result["response"] == "ok"
    print("actual dispatch verification counts:", counts)
    assert counts == {"health":1, "proof_read":1, "renderer_scan":1, "file_receipts":348, "dispatch":1}


@pytest.mark.parametrize("transition", ["ready", "binding", "owner", "runtime", "route", "process", "config", "endpoint"])
def test_stream_native_proof_binds_original_owner_before_dispatch(pinned_mini, monkeypatch, transition):
    cfg, proof, receipt = pinned_mini
    ready = SimpleNamespace(alias=cfg.alias, context=cfg.context)
    original_owner = object()
    runtime = SimpleNamespace(ready=ready, base_url="http://127.0.0.1:1234", owner=original_owner)
    runtime._process = object()
    runtime.config = cfg
    runtime._stream_owner = lambda: runtime.owner
    runtime._same_stream_owner = lambda current: current is runtime.owner
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL, cfg, identity_proof=receipt), runtime=runtime)
    provider._loaded_proof_binding = (ready, provider._proof_identity(proof))
    old_binding = provider._loaded_proof_binding
    original = ident.valid_basalt_artifact_proof
    def changed(*args, **kwargs):
        valid = original(*args, **kwargs)
        if transition == "ready":
            runtime.ready = SimpleNamespace(**vars(ready))
        elif transition == "binding":
            provider._loaded_proof_binding = tuple([ready, old_binding[1]])
        elif transition == "owner":
            runtime.owner = object()
        elif transition == "runtime":
            provider.runtime = SimpleNamespace(**vars(runtime))
        elif transition == "route":
            provider.route = replace(provider.route)
        elif transition == "process":
            runtime._process = object()
        elif transition == "config":
            runtime.config = replace(cfg)
        else:
            runtime.base_url = "http://127.0.0.1:4321"
        return valid
    monkeypatch.setattr("local_ai_hub.basalt_provider.valid_basalt_artifact_proof", changed)
    @contextmanager
    def stream(*args, **kwargs):
        pytest.fail("unverified replacement must never dispatch")
        yield
    runtime.open_stream = stream
    result = provider.request_stream("/api/generate", {"model":MINICPM_MODEL,"prompt":"fixture"},
                                     deadline=time.monotonic()+2)
    assert result["request_not_sent"] and result["operation_not_started"]
    assert result["error_code"] == "model_identity_changed" and result["outcome_unknown"] is False




@pytest.mark.parametrize("stage", ["health", "proof"])
def test_router_dispatch_fences_selected_provider_before_and_after_proof(pinned_mini, monkeypatch, stage):
    cfg, proof, receipt = pinned_mini
    ready = SimpleNamespace(alias=cfg.alias, context=cfg.context, plan={})
    runtime = SimpleNamespace(ready=ready,base_url="http://127.0.0.1:1234")
    provider = BasaltProvider(BasaltRoute(MINICPM_MODEL,cfg,identity_proof=receipt),runtime=runtime)
    provider._loaded_proof_binding=(ready,provider._proof_identity(proof))
    router = BasaltProviderRouter([provider])
    def swap():
        other=BasaltProvider(provider.route,runtime=runtime)
        other._loaded_proof_binding=provider._loaded_proof_binding
        router._providers[MINICPM_MODEL]=other
    def health(*args,**kwargs):
        if stage=="health":swap()
        return {"loaded":True,"model":cfg.alias,"service":"basalt","api_key":True,"max_context":cfg.context}
    runtime.request_json=health
    valid=ident.valid_basalt_artifact_proof
    def verify(*args,**kwargs):
        result=valid(*args,**kwargs)
        if stage=="proof":swap()
        return result
    monkeypatch.setattr("local_ai_hub.basalt_provider.valid_basalt_artifact_proof",verify)
    @contextmanager
    def forbidden(*args,**kwargs):
        pytest.fail("unselected provider must not dispatch")
        yield
    runtime.open_stream=forbidden
    result=router.request_stream("/api/generate",{"model":MINICPM_MODEL,"prompt":"fixture"},
                                 deadline=time.monotonic()+2)
    assert result["error_code"]=="model_identity_changed"
    assert result["request_not_sent"] and result["operation_not_started"]
    assert result["outcome_unknown"] is False
