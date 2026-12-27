"""Fast deterministic context reports real success and current evidence only."""
from types import SimpleNamespace
import copy
import hashlib
import os
import sqlite3

import pytest
from local_ai_hub import deterministic_analysis
from local_ai_hub.deterministic_analysis import DeterministicAnalysisMixin
from local_ai_hub.deterministic_build import DeterministicBuildMixin
from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.service_context import ServiceContextMixin
from local_ai_hub.service_repository import ServiceRepositoryMixin
from local_ai_hub.agent_context import ContextRequest


class Engine:
    context_pack=DeterministicAnalysisMixin.context_pack
    evidence=None
    code_index=object()

    def __init__(self,result=None,*,enabled=True):
        self.enabled=enabled;self.result=result;self.queries=[];self.rendered=[];self.symbols=[]
    def _root(self,root):return root
    def _terms(self,query):return query.split()
    def query(self,root,query,limit):
        self.queries.append((root,query,limit))
        if not self.enabled:return DeterministicBuildMixin.query(self,root,query,limit)
        if isinstance(self.result,Exception):raise self.result
        return copy.deepcopy(self.result)
    def render_answer(self,result,max_items):
        self.rendered.append((result,max_items));return 'synthetic facts' if result.get('facts') else 'no matching facts'
    def build_symbol_context(self,*args,**kwargs):
        self.symbols.append((args,kwargs));return ('',False)


class Service:
    fast_context=ServiceContextMixin.fast_context
    _repo_cached=ServiceRepositoryMixin._repo_cached
    _context_evidence_current=ServiceRepositoryMixin._context_evidence_current

    def __init__(self,engine=None,*,cached=None,recomputed=None,store=None,coalesced=False):
        self.deterministic=engine;self.config={'deterministic':{}}
        self.evidence_store=store;self.cached=cached;self.recomputed=recomputed;self.coalesced=coalesced
        self.cache_hits=[];self.computed=[];self.touches=[];self.compute_count=0;self.proofs=[]
        self.repo_flight=SimpleNamespace(get_or_compute=self.flight)
    def _touch_project(self,root):self.touches.append(root)
    def _repo_cache_state(self,root):return {'fingerprint':'same-observed-state','kind':'synthetic-ttl'}
    def flight(self,key,compute):
        self.cache_hits.append(key)
        if self.cached is not None:return copy.deepcopy(self.cached),not self.coalesced,self.coalesced
        value=compute();self.computed.append(value);return value,False,False
    def compute(self):self.compute_count+=1;return copy.deepcopy(self.recomputed)
    def request(self,root):return ContextRequest(task_id='inspect current',root=str(root),token_budget=4000,phase='fast')
    def raw_request(self,root,operation='fast-context'):
        return self._repo_cached(operation,str(root),{'query':'synthetic'},self.compute)


def test_actual_disabled_query_fails_without_facts_or_second_lookup(tmp_path,monkeypatch):
    engine=Engine(enabled=False);monkeypatch.setattr(deterministic_analysis,'build_symbol_context',engine.build_symbol_context)
    result=engine.context_pack(str(tmp_path),'inspect current')
    assert result['success'] is False and result['error_code']=='capability_feature_disabled'
    assert result['unsupported'] is True and result['status_code']==403
    assert result['context']=='' and result['evidence']==[] and not result['_cacheable']
    assert len(engine.queries)==1 and not engine.rendered and not engine.symbols


@pytest.mark.parametrize('bad',[None,[],{}, {'success':1}, {'success':False,'error':'private-opaque-synthetic'}, {'success':True,'evidence':None}, sqlite3.DatabaseError('private database fixture')])
def test_failed_or_malformed_query_truthful_unavailable(tmp_path,monkeypatch,bad):
    engine=Engine(bad);monkeypatch.setattr(deterministic_analysis,'build_symbol_context',engine.build_symbol_context)
    result=engine.context_pack(str(tmp_path),'inspect current')
    assert result['success'] is False and result['error_code']=='deterministic_context_unavailable'
    assert result['status_code']==503 and result['context']=='' and result['evidence']==[] and not result['_cacheable']
    assert 'private' not in repr(result) and not engine.rendered and not engine.symbols and len(engine.queries)==1


def test_explicit_query_policy_denial_not_native_unavailable(tmp_path,monkeypatch):
    engine=Engine({'success':False,'status_code':403,'policy_blocked':True,'error':'private fixture'})
    monkeypatch.setattr(deterministic_analysis,'build_symbol_context',engine.build_symbol_context)
    result=engine.context_pack(str(tmp_path),'inspect current')
    assert result['success'] is False and result['status_code']==403 and result['policy_blocked'] is True
    assert result['error_code']=='deterministic_context_policy_denied' and 'private' not in repr(result)
    assert not engine.rendered and not engine.symbols


def test_disabled_fast_never_reuses_previous_success_or_touches_project(tmp_path):
    engine=Engine(enabled=False);service=Service(engine,cached={'success':True,'context':'previous cached facts','evidence':[]})
    result=service.fast_context(service.request(tmp_path))
    assert result['success'] is False and result['unsupported'] is True and result['context']==''
    assert result['error_code']=='capability_feature_disabled' and 'continuation' not in result
    assert not service.cache_hits and not service.touches and not engine.queries


def test_missing_or_failed_fast_has_no_adaptive_continuation(tmp_path,monkeypatch):
    missing=Service();r=missing.fast_context(missing.request(tmp_path))
    assert r['success'] is False and r['status_code']==503 and not missing.cache_hits and 'continuation' not in r
    engine=Engine({'success':False});service=Service(engine);monkeypatch.setattr(deterministic_analysis,'build_symbol_context',engine.build_symbol_context)
    result=service.fast_context(service.request(tmp_path))
    assert result['success'] is False and result['context']=='' and result['evidence']==[] and 'continuation' not in result
    assert service.computed[0]['_cacheable'] is False and '_cacheable' not in result and not engine.symbols
    cached_failure=Service(engine,cached={'success':False,'error_code':'fixture_failure','context':'stale','evidence':[{'path':'old'}],'continuation':{'available':True}})
    result=cached_failure.fast_context(cached_failure.request(tmp_path))
    assert result['error_code']=='fixture_failure' and result['context']=='' and result['evidence']==[] and 'continuation' not in result


def test_malformed_success_cache_result_never_claims_fast_context(tmp_path):
    engine=Engine({'success':True,'evidence':[]});service=Service(engine,cached={'success':True,'result':'not a context pack'})
    result=service.fast_context(service.request(tmp_path))
    assert result['success'] is False and result['error_code']=='deterministic_context_unavailable' and 'continuation' not in result


@pytest.mark.parametrize('facts',[[],[{'name':'synthetic invoice'}]])
def test_valid_empty_and_observed_facts_remain_successful(tmp_path,monkeypatch,facts):
    engine=Engine({'success':True,'facts':facts,'evidence':[]});service=Service(engine);monkeypatch.setattr(deterministic_analysis,'build_symbol_context',engine.build_symbol_context)
    result=service.fast_context(service.request(tmp_path))
    assert result['success'] is True and result['evidence']==[] and result['deterministic']['facts']==facts
    assert result['context_source']=='deterministic-fast' and result['semantic_used'] is False and result['continuation']['available'] is True
    assert len(engine.queries)==len(engine.symbols)==1


@pytest.fixture
def evidence_fixture(tmp_path,monkeypatch):
    root=tmp_path/'repo';root.mkdir();src=root/'sample.txt';src.write_bytes(b'old alpha\nold beta\n')
    store=EvidenceStore(tmp_path/'state');validations=[];groups=[]
    validate=store.validate_current_many;verify=store._verify_source_rows
    def track_validate(ids):validations.append(tuple(ids));return validate(ids)
    def track_verify(root_s,path,rows):groups.append((root_s,path,len(rows)));return verify(root_s,path,rows)
    monkeypatch.setattr(store,'validate_current_many',track_validate);monkeypatch.setattr(store,'_verify_source_rows',track_verify)
    def pack():
        raw=src.read_bytes();digest=hashlib.sha256(raw).hexdigest();lines=raw.decode().splitlines();ids=[]
        for i,line in enumerate(lines,1):
            eid=store.put(str(root),{'path':'sample.txt','file_sha256':digest,'start_line':i,'end_line':i,'text':line});assert eid;ids.append(eid)
        return {'success':True,'context':raw.decode(),'evidence':[{'evidence_id':eid} for eid in ids]}
    return root,src,store,pack(),pack,validations,groups


def change_same_metadata(src):
    before=src.stat();src.write_bytes(b'new alpha\nnew beta\n');os.utime(src,ns=(before.st_atime_ns,before.st_mtime_ns));after=src.stat();assert before.st_size==after.st_size and before.st_mtime_ns==after.st_mtime_ns


def test_current_fast_cache_consumes_one_existing_proof(evidence_fixture):
    root,src,store,old,pack,validations,groups=evidence_fixture;service=Service(cached=old,recomputed=old,store=store)
    result=service.raw_request(root)
    assert result['success'] is True and result['context']==old['context'] and result['cache_hit'] is True
    assert service.compute_count==0 and len(validations)==1 and groups==[(str(root),'sample.txt',2)]
    validations.clear();groups.clear()
    fresh=Service(recomputed=old,store=store)
    result=fresh.raw_request(root)
    assert result['success'] and not result['cache_hit'] and fresh.compute_count==1
    assert len(validations)==1 and groups==[(str(root),'sample.txt',2)]


@pytest.mark.parametrize('coalesced',[False,True])
def test_stale_hit_or_coalesced_recomputes_fresh_once(evidence_fixture,coalesced):
    root,src,store,old,pack,validations,groups=evidence_fixture;change_same_metadata(src);new=pack()
    service=Service(cached=old,recomputed=new,store=store,coalesced=coalesced)
    result=service.raw_request(root)
    assert result['success'] is True and result['context']==new['context'] and result['evidence']==new['evidence']
    assert not result['cache_hit'] and not result['coalesced'] and result['workspace_cache']['reason']=='stale_context_evidence'
    assert service.compute_count==1 and len(validations)==2 and groups==[(str(root),'sample.txt',2)]*2


@pytest.mark.parametrize('cached',[True,False])
def test_stale_fresh_or_recomputed_pack_never_returns_old_text_or_duplicate_proof(evidence_fixture,cached):
    root,src,store,old,pack,validations,groups=evidence_fixture;change_same_metadata(src)
    service=Service(cached=old if cached else None,recomputed=old,store=store)
    result=service.raw_request(root)
    assert result['success'] is False and result['status_code']==409 and result['error_code']=='stale_context_evidence'
    assert result['terminal'] and not result['retryable'] and result['stale'] and result['context']=='' and result['evidence']==[]
    assert 'old alpha' not in repr(result) and service.compute_count==1
    assert len(validations)==(2 if cached else 1) and len(groups)==len(validations)


@pytest.mark.parametrize('operation',['hybrid-context','deterministic-context'])
def test_other_context_fresh_stale_uses_one_proof_without_contract_change(evidence_fixture,operation):
    root,src,store,old,pack,validations,groups=evidence_fixture;change_same_metadata(src)
    service=Service(recomputed=old,store=store)
    result=service.raw_request(root,operation)
    assert result=={'success':False,'terminal':True,'retryable':False,'stale':True,'root':str(root),
                    'operation':operation,'error':'context source evidence is stale or cannot be verified'}
    assert service.compute_count==1 and len(validations)==1 and len(groups)==1


def test_empty_evidence_no_verification_and_other_context_valid_hit_same(evidence_fixture):
    root,src,store,old,pack,validations,groups=evidence_fixture
    empty={'success':True,'context':'no facts','evidence':[]};service=Service(cached=empty,recomputed=empty,store=store)
    result=service.raw_request(root)
    assert result['success'] and result['cache_hit'] and result['context']=='no facts'
    assert not validations and not groups
    for operation in ('hybrid-context','deterministic-context'):
        validations.clear();groups.clear();service=Service(cached=old,recomputed=old,store=store)
        result=service.raw_request(root,operation)
        assert result['success'] and result['cache_hit'] and result['context']==old['context']
        assert len(validations)==1 and groups==[(str(root),'sample.txt',2)]


def test_actual_fast_http_disabled_failed_stale_and_valid_contract(tmp_path,monkeypatch):
    import json
    import threading
    import urllib.error
    import urllib.request
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp

    root=tmp_path/'repo';root.mkdir()
    cfg=tmp_path/'config.toml'
    cfg.write_text(f'[local_ai_hub]\nconfig_schema_version=1\n[server]\nbind="127.0.0.1"\nport=11497\nstate_dir="{(tmp_path/"state").as_posix()}"\n'
        f'[security]\nallowed_roots=["{root.as_posix()}"]\n[preprocessing]\nenabled=false\n[ollama]\nenabled=false\n',encoding='utf-8')
    app=LocalAIApp(str(cfg));services=app.services;old_engine=services.deterministic
    engine=Engine(enabled=False);monkeypatch.setattr(deterministic_analysis,'build_symbol_context',engine.build_symbol_context)
    services.deterministic=engine
    monkeypatch.setattr(services,'_generate',lambda *_a,**_k:pytest.fail('fast context must never generate'))
    touches=[];cache_calls=[];cached=[{'success':True,'context':'previous cached facts','evidence':[]}]
    monkeypatch.setattr(services,'_touch_project',lambda r:touches.append(r))
    monkeypatch.setattr(services,'_repo_cache_state',lambda r:{'fingerprint':'same fixture'})
    def flight(key,compute):
        cache_calls.append(key)
        return (copy.deepcopy(cached[0]),True,False) if cached else (compute(),False,False)
    monkeypatch.setattr(services,'repo_flight',SimpleNamespace(get_or_compute=flight))
    previous=http_server.APP;http_server.APP=app
    server=http_server.LocalAIHTTPServer(('127.0.0.1',0),http_server.Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    def post():
        request=urllib.request.Request(f'http://127.0.0.1:{server.server_address[1]}/api/context/pack',
            data=json.dumps({'root':str(root),'query':'inspect current','mode':'fast','max_tokens':512}).encode(),headers={'Content-Type':'application/json'},method='POST')
        try:
            with urllib.request.urlopen(request,timeout=5) as response:return response.status,json.load(response)
        except urllib.error.HTTPError as error:
            with error:return error.code,json.load(error)
    try:
        status,body=post()
        assert status==403 and body['success'] is False and body['error_code']=='capability_feature_disabled' and not body.get('continuation')
        assert not touches and not cache_calls
        engine.enabled=True;engine.result={'success':False};cached.clear()
        status,body=post()
        assert status==503 and body['error_code']=='deterministic_context_unavailable' and not body.get('continuation') and body['context']==''
        engine.result={'success':True,'evidence':[]}
        status,body=post()
        assert status==200 and body['success'] and body['delivery_mode']=='fast' and body['continuation']['available'] is True
        src=root/'sample.txt';src.write_text('old\n',encoding='utf-8')
        eid=services.evidence_store.put(str(root),{'path':'sample.txt','file_sha256':hashlib.sha256(src.read_bytes()).hexdigest(),'start_line':1,'end_line':1,'text':'old'})
        stale={'success':True,'context':'old','evidence':[{'evidence_id':eid}]};cached.append(stale);src.write_text('new\n',encoding='utf-8')
        services.deterministic=SimpleNamespace(enabled=True,context_pack=lambda *_a,**_k:copy.deepcopy(stale))
        status,body=post()
        assert status==409 and body['success'] is False and body['error_code']=='stale_context_evidence' and body['context']=='' and body['evidence']==[] and not body.get('continuation')
    finally:
        services.deterministic=old_engine;server.shutdown();server.server_close();thread.join(timeout=2);http_server.APP=previous;app.close()
