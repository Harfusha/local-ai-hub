import hashlib
import json
import struct
from pathlib import Path
from types import SimpleNamespace
import pytest
from local_ai_hub.basalt_identity import (read_basalt_pack_metadata, verify_basalt_file, valid_basalt_file_receipt,
    prepare_basalt_identity_receipt, observe_basalt_identity, _QWEN4_ENCODER_FILES)


def pack(path, *, protocol=None, template=True, overlap=False, wrong_hash=False, version=2):
    header=struct.Struct('<8sIIQBB6s32s');entry=struct.Struct('<64sQQ32sB15s');align=2<<20
    kv={"general.architecture":"gemma4" if protocol is None else "qwen4exp"}
    if protocol: kv['tokenizer.chat_protocol']=protocol
    data={"meta":json.dumps({"gguf_kv":kv,"stq":{"format":"fixture-stq","avg_bpw":3.0}}).encode(),
          "tokenizer/vocab.json":b'{"a":1}',"tokenizer/merges.txt":b'a b'}
    if template:data["tokenizer/chat_template.jinja"]=b'{{ fixture }}'
    table=[]
    with path.open('wb') as f:
        for idx,(name,raw) in enumerate(data.items()):
            off=(idx+1)*align; f.seek(off);f.write(raw)
            table.append(entry.pack(name.encode(),align if overlap and idx==1 else off,len(raw),
                                    b'X'*32 if wrong_hash and idx==1 else hashlib.sha256(raw).digest(),0,b'\0'*15))
        end=f.tell();f.seek(0);f.write(header.pack(b'BASALTMF',version,len(table),end,0,0,b'\0'*6,b'\0'*32)+b''.join(table))
    return path


def ready(cfg,architecture):
    return SimpleNamespace(alias=cfg.alias,architecture=architecture,context=cfg.context,gpu_index=cfg.gpu_index,
        native_model='fixture',health={'loaded':True,'model':cfg.alias,'service':'basalt','api_key':True,'max_context':cfg.context},
        model={'id':cfg.alias,'owned_by':'basalt','status':{'value':'loaded'},'context_length':cfg.context,
               'basalt':{'gpu_ids':[0],'kv':cfg.kv}},
        plan={'arch':architecture,'model':'fixture','spec':cfg.spec,'memory':{'context':cfg.context,'kv':cfg.kv},
              'cards':[{'smi':cfg.gpu_index,'name':'fixture GPU'}]})


def test_exact_embedded_template_tokenizer_and_stat_bound_receipt(tmp_path,monkeypatch):
    p=pack(tmp_path/'a.basalt');exe=tmp_path/'bin'/'basalt.exe';exe.parent.mkdir();exe.write_bytes(b'engine')
    metadata=read_basalt_pack_metadata(p)
    assert metadata['embedded_template_digest']==hashlib.sha256(b'{{ fixture }}').hexdigest()
    assert metadata['tokenizer_sections']['tokenizer/vocab.json']==hashlib.sha256(b'{"a":1}').hexdigest()
    proof=prepare_basalt_identity_receipt(p,exe,runtime_version='0.11.0')
    from local_ai_hub.basalt_runtime import BasaltConfig
    route=SimpleNamespace(logical_model='basalt:test',native=BasaltConfig(exe,Path('python'),p,'fixture'))
    actual=ready(route.native,'gemma4')
    # Hot-path identity does not re-open the artifact or hash it.
    monkeypatch.setattr('local_ai_hub.basalt_identity.verify_basalt_file',lambda *a,**k:pytest.fail('hot hash'))
    monkeypatch.setattr('local_ai_hub.basalt_identity.read_basalt_pack_metadata',lambda *a,**k:pytest.fail('hot metadata read'))
    identity=observe_basalt_identity(route,actual,proof)
    assert identity['model_digest']==proof['pack']['sha256'] and identity['tokenizer_digest']==metadata['tokenizer_digest']
    assert identity['template_digest']==metadata['embedded_template_digest'] and identity['physical_qualification'] is False
    assert observe_basalt_identity(route,actual,None) is None
    actual.plan['spec']=99
    assert observe_basalt_identity(route,actual,proof) is None
    actual.plan['spec']=route.native.spec
    exe.write_bytes(b'new-engine')
    assert observe_basalt_identity(route,actual,proof) is None


@pytest.mark.parametrize('bad',[{'overlap':True},{'wrong_hash':True},{'version':3}])
def test_bad_pack_refused_without_loading(tmp_path,bad):
    p=pack(tmp_path/'bad.basalt',**bad)
    with pytest.raises(ValueError):read_basalt_pack_metadata(p)


def test_builtin_qwen4_encoder_source_bundle_is_not_fake_jinja(tmp_path):
    p=pack(tmp_path/'a.basalt',protocol='qwen4',template=False)
    exe=tmp_path/'bin'/'basalt.exe';exe.parent.mkdir();exe.write_bytes(b'engine')
    for name in _QWEN4_ENCODER_FILES:
        path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(name.encode())
    proof=prepare_basalt_identity_receipt(p,exe,runtime_version='0.11.0')
    assert proof['template_source']=='native_qwen4_encoder_source_bundle' and proof['metadata']['embedded_template_digest'] is None
    from local_ai_hub.basalt_runtime import BasaltConfig
    route=SimpleNamespace(logical_model='basalt:test',native=BasaltConfig(exe,Path('python'),p,'fixture'))
    actual=ready(route.native,'qwen4exp')
    assert observe_basalt_identity(route,actual,proof)['template_digest']==proof['template_digest']
    (tmp_path/_QWEN4_ENCODER_FILES[0]).write_bytes(b'changed source')
    assert observe_basalt_identity(route,actual,proof) is None


@pytest.mark.parametrize("changed", ["renderer", "weights"])
def test_inventory_does_not_verify_changed_renderer_or_weights(tmp_path, monkeypatch, changed):
    from local_ai_hub.basalt_provider import BasaltProvider, BasaltRoute
    from local_ai_hub.basalt_runtime import BasaltConfig

    weights = pack(tmp_path / "model.basalt", protocol="qwen4", template=False)
    exe = tmp_path / "bin" / "basalt.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"engine")
    for name in _QWEN4_ENCODER_FILES:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
    proof = prepare_basalt_identity_receipt(weights, exe, runtime_version="0.11.0")
    receipt = tmp_path / "proof.json"
    receipt.write_text(json.dumps(proof), encoding="utf-8")
    cfg = BasaltConfig(exe, Path("python"), weights, "fixture")
    native_ready = ready(cfg, "qwen4exp")
    runtime = SimpleNamespace(ready=native_ready, base_url="local", request_json=lambda *_a, **_k: {
        "loaded": True, "model": cfg.alias, "service": "basalt", "api_key": True, "max_context": cfg.context,
    })
    provider = BasaltProvider(BasaltRoute("basalt:test", cfg, identity_proof=receipt), runtime=runtime)
    provider._loaded_proof_binding = (native_ready, provider._proof_identity(proof))
    monkeypatch.setattr("local_ai_hub.basalt_identity.verify_basalt_file", lambda *_a, **_k: pytest.fail("hot hash"))
    monkeypatch.setattr("local_ai_hub.basalt_identity.read_basalt_pack_metadata", lambda *_a, **_k: pytest.fail("hot read"))
    assert provider._identity_proof() is not None
    assert provider.native_admission_valid()
    assert provider.inventory()["models"][0]["digest"] == proof["pack"]["sha256"]
    (tmp_path / _QWEN4_ENCODER_FILES[0] if changed == "renderer" else weights).write_bytes(b"changed artifact")
    assert provider._identity_proof() is None
    assert not provider.native_admission_valid()
    result = provider.request_stream("/api/generate", {"model": "basalt:test", "prompt": "fixture"}, deadline=1)
    assert result["request_not_sent"] is True
    row = provider.inventory()["models"][0]
    assert row["identity_verified"] is False and row["digest"] is None


def test_external_digest_without_same_stat_provenance_never_reused(tmp_path):
    p=tmp_path/'asset';p.write_bytes(b'original')
    proof=verify_basalt_file(p,expected_sha256=hashlib.sha256(b'original').hexdigest())
    assert valid_basalt_file_receipt(p,proof)
    assert not valid_basalt_file_receipt(p,{'sha256':proof['sha256']})
    p.write_bytes(b'changed')
    assert not valid_basalt_file_receipt(p,proof)
    with pytest.raises(ValueError,match='SHA-256 mismatch'):
        verify_basalt_file(p,expected_sha256=proof['sha256'])


def test_provider_identity_receipt_is_live_and_stat_bound(tmp_path):
    from local_ai_hub.basalt_provider import BasaltProvider, BasaltRoute, BasaltProviderRouter
    from local_ai_hub.basalt_runtime import BasaltConfig
    p = pack(tmp_path/'model.basalt')
    exe = tmp_path/'basalt.exe'; exe.write_bytes(b'engine')
    receipt = tmp_path/'proof.json'
    proof = prepare_basalt_identity_receipt(p, exe, runtime_version='0.11.0')
    receipt.write_text(json.dumps(proof), encoding='utf-8')
    cfg = BasaltConfig(exe, Path('python'), p, 'fixture')
    runtime = SimpleNamespace(ready=None, base_url='http://127.0.0.1:1234')
    provider = BasaltProvider(BasaltRoute('basalt:test', cfg, identity_proof=receipt), runtime=runtime)
    router = BasaltProviderRouter([provider])
    assert router.listing()[0]['digest'] == proof['pack']['sha256']
    assert router.execution_identity('basalt:test') is None
    runtime.start = lambda **kwargs: setattr(runtime, 'ready', ready(cfg, 'gemma4'))
    provider.prepare('basalt:test', deadline=__import__('time').monotonic()+10,
                     should_stop=None, admit=lambda: {'state': 'admitted'})
    runtime.request_json = lambda *_args, **_kwargs: {'loaded': True, 'model': cfg.alias, 'service': 'basalt', 'api_key': True, 'max_context': cfg.context}
    assert router.execution_identity('basalt:test')['identity_verified'] is True
    original = runtime.ready
    runtime.ready = ready(cfg, 'gemma4')
    assert router.execution_identity('basalt:test') is None
    runtime.ready = original
    receipt.write_text(json.dumps({**proof, 'extra': 'changed'}), encoding='utf-8')
    assert router.execution_identity('basalt:test') is None
    result = provider.request_stream('/api/generate', {'model': 'basalt:test', 'prompt': 'fixture'},
                                     deadline=__import__('time').monotonic()+10)
    assert result['error_code'] == 'model_identity_changed' and result['request_not_sent']
    receipt.write_text(json.dumps(proof), encoding='utf-8')
    assert router.execution_identity('basalt:test', {'options': {'num_ctx': cfg.context+1}}) is None
    exe.write_bytes(b'changed-engine')
    assert router.model_digest('basalt:test') is None
    assert router.execution_identity('basalt:test') is None

def test_explicit_prefill_identity_is_observed_and_default_hash_unchanged(tmp_path):
    from dataclasses import replace
    from local_ai_hub.basalt_runtime import BasaltConfig
    p = pack(tmp_path/'model.basalt'); exe = tmp_path/'basalt.exe'; exe.write_bytes(b'engine')
    proof = prepare_basalt_identity_receipt(p, exe, runtime_version='0.11.0')
    cfg = BasaltConfig(exe, Path('python'), p, 'fixture')
    route = SimpleNamespace(logical_model='basalt:test', native=cfg)
    original = observe_basalt_identity(route, ready(cfg, 'gemma4'), proof)
    assert 'prefill_chunk_tokens' not in original['provider_settings']
    route.native = replace(cfg, prefill_chunk_tokens=4096)
    actual = ready(route.native, 'gemma4')
    assert observe_basalt_identity(route, actual, proof) is None
    actual.prefill_chunk_tokens = 4096
    configured = observe_basalt_identity(route, actual, proof)
    assert configured['provider_settings']['prefill_chunk_tokens'] == 4096
    assert configured['provider_settings_hash'] != original['provider_settings_hash']


def _real_general_role(tmp_path):
    from local_ai_hub.basalt_provider import BasaltProvider, BasaltProviderRouter, BasaltRoute
    from local_ai_hub.basalt_runtime import BasaltConfig
    alias = 'basalt:test-general'
    weights = pack(tmp_path/'model.basalt',protocol='qwen4',template=False)
    exe=tmp_path/'bin'/'basalt.exe';exe.parent.mkdir();exe.write_bytes(b'engine')
    py=tmp_path/'python.exe';py.write_bytes(b'python')
    for name in _QWEN4_ENCODER_FILES:
        path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(name.encode())
    proof=prepare_basalt_identity_receipt(weights,exe,runtime_version='0.11.0')
    receipt=tmp_path/'proof.json';receipt.write_text(json.dumps(proof),encoding='utf-8')
    cfg=BasaltConfig(exe,py,weights,'fixture')
    native_ready=ready(cfg,'qwen4exp')
    native=SimpleNamespace(ready=native_ready,base_url='http://127.0.0.1:1234',_process=object(),token=object())
    native._stream_owner=lambda:native.token
    native._same_stream_owner=lambda token:native.token is token
    native.request_json=lambda *_a,**_kw:native_ready.health
    provider=BasaltProvider(BasaltRoute(alias,cfg,identity_proof=receipt),runtime=native)
    provider._loaded_proof_binding=(native_ready,provider._proof_identity(proof))
    router=BasaltProviderRouter([provider])
    config={'models':{'general':alias},'features':{'tasks':True,'local_models':True},'ollama':{'enabled':False},
            'llama_cpp':{'mode':'off'}, '_hardware':{'basalt':{'compatible':True,'candidate':{'pack':'fixture'}}},
            'basalt':{'enabled':True,'models':{alias:{'pack':str(weights),'alias':cfg.alias,'executable':str(exe),'python':str(py)}}}}
    app=SimpleNamespace(config=config,runtime=SimpleNamespace(basalt=router),scheduler=SimpleNamespace(submit_resident_basalt=lambda *_a,**_kw:pytest.fail('read-only projection dispatched')))
    return app,router,provider,native,proof


def test_real_general_role_uses_one_exact_receipt_and_health(tmp_path,monkeypatch):
    from local_ai_hub import basalt_identity as ident
    from local_ai_hub.resident_model_projection import resident_general_route
    app,router,provider,native,proof=_real_general_role(tmp_path)
    counts={'health':0,'proof_read':0,'file_receipts':0}
    original_receipt,original_read=ident.valid_basalt_file_receipt,provider._read_identity_proof
    def verified(*a,**kw):
        counts['file_receipts']+=1
        return original_receipt(*a,**kw)
    def read():
        counts['proof_read']+=1
        return original_read()
    def health(*a,**kw):
        counts['health']+=1
        return native.ready.health
    monkeypatch.setattr(ident,'valid_basalt_file_receipt',verified)
    monkeypatch.setattr(provider,'_read_identity_proof',read)
    native.request_json=health
    result=resident_general_route(app)['role_projection']
    assert result['eligible'] is True and result['model']['digest']==proof['pack']['sha256']
    print('native general role receipt counts:',counts)
    assert counts=={'health':1,'proof_read':1,'file_receipts':8}
    # The exact prior binding does not qualify a changed renderer.
    source=provider.route.native.executable.parent.parent/_QWEN4_ENCODER_FILES[0]
    source.write_bytes(b'changed source')
    assert resident_general_route(app)['role_projection']['reason']=='identity_unverified'


@pytest.mark.parametrize('change',['ready','binding','endpoint','owner','router','config','route_config','feature'])
def test_real_general_role_rejects_drift_after_selected_observation(tmp_path,monkeypatch,change):
    from local_ai_hub.resident_model_projection import resident_general_route
    from local_ai_hub.basalt_provider import BasaltProvider,BasaltRoute
    app,router,provider,native,_proof=_real_general_role(tmp_path)
    cold=BasaltProvider(BasaltRoute('basalt:cold-other',provider.route.native),runtime=SimpleNamespace(ready=None))
    router._providers[cold.route.logical_model]=cold
    original=provider.inventory
    def drift(*a,**kw):
        result=original(*a,**kw)
        if change=='ready': native.ready=SimpleNamespace(**vars(native.ready))
        elif change=='binding': provider._loaded_proof_binding=tuple(list(provider._loaded_proof_binding))
        elif change=='endpoint': native.base_url='http://127.0.0.1:4321'
        elif change=='owner': native.token=object()
        elif change=='router': app.runtime.basalt=SimpleNamespace()
        elif change=='config': app.config={**app.config,'models':{'general':'basalt:foreign'}}
        elif change=='route_config': app.config['basalt']['models'][provider.route.logical_model]['alias']='foreign'
        elif change=='feature': app.config['features']['tasks']=False
        return result
    monkeypatch.setattr(provider,'inventory',drift)
    projected=resident_general_route(app)['role_projection']
    assert projected['eligible'] is False and projected['model'] is None


def test_real_general_role_checks_selected_artifact_after_other_owned_occupancy(tmp_path,monkeypatch):
    from local_ai_hub.resident_model_projection import resident_general_route
    from local_ai_hub.basalt_provider import BasaltProvider,BasaltRoute
    app,router,provider,_native,_proof=_real_general_role(tmp_path)
    cold=BasaltProvider(BasaltRoute('basalt:cold-other',provider.route.native),runtime=SimpleNamespace(ready=None))
    router._providers[cold.route.logical_model]=cold
    original=cold.inventory
    def edit_after_other(*a,**kw):
        result=original(*a,**kw)
        renderer=provider.route.native.executable.parent.parent/_QWEN4_ENCODER_FILES[0]
        renderer.write_bytes(b'changed source')
        return result
    monkeypatch.setattr(cold,'inventory',edit_after_other)
    result=resident_general_route(app)['role_projection']
    assert result['eligible'] is False and result['reason']=='identity_unverified'


def test_general_role_real_loopback_preserves_receipt_and_ordinary_inventory(tmp_path, monkeypatch):
    from http.client import HTTPConnection
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from unittest.mock import Mock
    from local_ai_hub import http_server
    from local_ai_hub import basalt_identity as ident

    app, router, provider, native, proof = _real_general_role(tmp_path)
    app.config["server"] = {"bind": "127.0.0.1", "state_dir": str(tmp_path)}
    app.config["telemetry"] = {"mode": "off"}
    broad = Mock(return_value={"backend_available": True, "complete": True, "models": []})
    app.runtime.loaded_model_inventory = broad
    counts = {"health": 0, "proof_read": 0, "file_receipts": 0}
    original_receipt, original_read, original_health = (
        ident.valid_basalt_file_receipt, provider._read_identity_proof, native.request_json,
    )

    def counted_receipt(*args, **kwargs):
        counts["file_receipts"] += 1
        return original_receipt(*args, **kwargs)

    def counted_read():
        counts["proof_read"] += 1
        return original_read()

    def counted_health(*args, **kwargs):
        counts["health"] += 1
        return original_health(*args, **kwargs)

    monkeypatch.setattr(ident, "valid_basalt_file_receipt", counted_receipt)
    monkeypatch.setattr(provider, "_read_identity_proof", counted_read)
    monkeypatch.setattr(native, "request_json", counted_health)
    monkeypatch.setattr(http_server, "APP", app)
    with ThreadingHTTPServer(("127.0.0.1", 0), http_server.Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(path):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.request("GET", path)
                response = connection.getresponse()
                return response.status, json.loads(response.read())
            finally:
                connection.close()

        try:
            status, body = request("/api/models/resident?role=general")
            assert status == 200 and body["success"] is True
            route = body["role_projection"]
            assert route["eligible"] is True and route["model"]["digest"] == proof["pack"]["sha256"]
            assert counts == {"health": 1, "proof_read": 1, "file_receipts": 8}
            broad.assert_not_called()

            status, body = request("/api/models/resident?role=unknown")
            assert status == 400 and body["success"] is False
            assert body["error_code"] == "unsupported_resident_role"
            assert counts == {"health": 1, "proof_read": 1, "file_receipts": 8}
            broad.assert_not_called()

            status, body = request("/api/models/resident")
            assert status == 200 and body["loaded_models_available"] is True
            assert body["loaded_model_details"] == [] and "role_projection" not in body
            broad.assert_called_once()
            assert counts == {"health": 1, "proof_read": 1, "file_receipts": 8}

            renderer = provider.route.native.executable.parent.parent / _QWEN4_ENCODER_FILES[0]
            renderer.write_bytes(b"changed renderer")
            status, body = request("/api/models/resident?role=general")
            assert status == 200 and body["success"] is True
            route = body["role_projection"]
            assert route["eligible"] is False and route["reason"] == "identity_unverified"
            assert route["model"] is None
            broad.assert_called_once()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()
