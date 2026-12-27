from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
from threading import Event,Lock

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools
import local_ai_hub.deterministic_build as module
import pytest


def digest(raw):return hashlib.sha256(raw).hexdigest()

@contextmanager
def _engine(tmp_path):
    cfg={'server':{'state_dir':str(tmp_path/'state')}};engine=DeterministicEngine(cfg,RepositoryTools(cfg))
    try:yield engine
    finally:engine.close()

def _seed(engine,base,name='common',count=600):
    base.mkdir();p=base/'package.json';raw=json.dumps({'dependencies':{f'{name}-{i:04}':str(i) for i in reversed(range(count))},'scripts':{f'task-{i:03}':str(i) for i in reversed(range(130))}}).encode();p.write_bytes(raw);h=digest(raw)
    assert engine.update_file(str(base),p.name,h)['success'] and engine.refresh_manifests(str(base))['success']
    return p,h


def test_exact_digest_prefix_is_reused_and_bounded_by_existing_immutable_entry(tmp_path,monkeypatch):
    with _engine(tmp_path) as engine:
        a,ha=_seed(engine,tmp_path/'a');b,hb=_seed(engine,tmp_path/'b');assert ha==hb
        expected=engine.lexical_projection(str(a.parent),a.name,500000);other=engine.lexical_projection(str(b.parent),b.name,500000)
        seen=[];old=module._manifest_projection_prefix
        def tracked(parsed):seen.append(True);return old(parsed)
        monkeypatch.setattr(module,'_manifest_projection_prefix',tracked)
        assert engine.lexical_projection(str(a.parent),a.name,500000,expected_hash=ha)==expected
        assert engine.lexical_projection(str(b.parent),b.name,500000,expected_hash=hb)==other
        assert seen==[True]
        key=f'{ha}:{module._MANIFEST_BLOB_VERSION}:package.json';entry=engine._manifest_blob_l1.get(key)
        assert type(entry.deps) is tuple and type(entry.scripts) is tuple
        prefix=entry.projection();assert len(prefix[0])==400 and len(prefix[1])==120
        original_ids={id(row) for row in (*entry.deps,*entry.scripts)}
        assert all(id(row) in original_ids for row in (*prefix[0],*prefix[1]))
        with pytest.raises(TypeError):entry.deps[0][0]='mutated'
        assert seen==[True]
        engine._manifest_blob_l1.clear()
        assert engine.lexical_projection(str(b.parent),b.name,500000,expected_hash=hb)==other and seen==[True,True]
        # Every request still checks its own root/path exact current fact receipt.
        b.write_bytes(b'{"dependencies":{"new-fixture":"1"}}');fresh=digest(b.read_bytes())
        assert engine.update_file(str(b.parent),b.name,fresh)['success']
        assert engine.lexical_projection(str(b.parent),b.name,expected_hash=hb) is None and seen==[True,True]
        assert engine.refresh_manifests(str(b.parent))['success']
        projection=engine.lexical_projection(str(b.parent),b.name,expected_hash=fresh)
        assert projection and 'new-fixture' in projection and 'common-0000' not in projection and seen==[True,True,True]


def test_same_entry_concurrent_calls_compute_once_distinct_entry_is_not_blocked(tmp_path,monkeypatch):
    with _engine(tmp_path) as engine:
        a,ha=_seed(engine,tmp_path/'a');b,hb=_seed(engine,tmp_path/'b');c,hc=_seed(engine,tmp_path/'c','distinct');assert ha==hb!=hc
        started=Event();release=Event();seen=[];guard=Lock();old=module._manifest_projection_prefix
        def tracked(parsed):
            key=parsed[0][0][0].split('-')[0]
            with guard:seen.append(key)
            if key=='common':started.set();assert release.wait(5)
            return old(parsed)
        monkeypatch.setattr(module,'_manifest_projection_prefix',tracked)
        def project(p,h):return engine.lexical_projection(str(p.parent),p.name,500000,expected_hash=h)
        with ThreadPoolExecutor(max_workers=3) as pool:
            one=pool.submit(project,a,ha);assert started.wait(5)
            two=pool.submit(project,b,hb);three=pool.submit(project,c,hc)
            try:
                assert 'distinct-0000' in three.result(timeout=5)
                with guard:assert seen.count('common')==1 and seen.count('distinct')==1
            finally:release.set()
            assert one.result(timeout=5)==two.result(timeout=5)
        assert seen.count('common')==1 and seen.count('distinct')==1


def test_eviction_during_inflight_prefix_does_not_reinsert_old_entry(tmp_path,monkeypatch):
    with _engine(tmp_path) as engine:
        a,h=_seed(engine,tmp_path/'a');started=Event();release=Event();calls=[];old=module._manifest_projection_prefix
        def tracked(parsed):
            calls.append(True)
            if len(calls)==1:started.set();assert release.wait(5)
            return old(parsed)
        monkeypatch.setattr(module,'_manifest_projection_prefix',tracked)
        key=f'{h}:{module._MANIFEST_BLOB_VERSION}:package.json'; prior=engine._manifest_blob_l1.get(key)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending=pool.submit(engine.lexical_projection,str(a.parent),a.name,12000,expected_hash=h)
            assert started.wait(5)
            try:engine._manifest_blob_l1.clear();assert engine._manifest_blob_l1.get(key) is None
            finally:release.set()
            delivered=pending.result(timeout=5);assert delivered
        assert engine._manifest_blob_l1.get(key) is None and calls==[True]
        assert engine.lexical_projection(str(a.parent),a.name,12000,expected_hash=h)==delivered
        assert calls==[True,True] and engine._manifest_blob_l1.get(key) is not prior
