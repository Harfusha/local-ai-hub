from contextlib import closing
import hashlib
import json
from test_preprocess_rag_projection_loop import _build,_row,_ref,_source

OLD=b'def alpha_old():\n    return 1\n'
NEW=b'def bravo_new():\n    return 1\n'
def digest(data):return hashlib.sha256(data).hexdigest()

def _card(prep,root,path):
    with closing(prep._connect()) as con:
        row=con.execute('SELECT c.content_hash,c.model,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? AND f.path=?',(str(root),path)).fetchone()
        return (row[0],row[1],json.loads(row[2])) if row else None

def test_actual_fast_update_failed_facts_never_stamp_old_symbols_under_new_ref(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch,extras=True) as (root,prep,rag,embed):
        path='stale.py'; file=root/path; engine=prep.deterministic
        file.write_bytes(OLD); before=prep.fast_update_file(str(root),path)
        assert before['success'] and before['deterministic_updated'] and before['content_hash']==digest(OLD)
        assert 'alpha_old' in engine.file_card(str(root),path)['card']['symbols']
        file.write_bytes(NEW)
        # The real fast update commits current ref/source before the optional
        # deterministic owner catches its independent failure.
        monkeypatch.setattr(engine,'update_file',lambda *a,**k: {'success':False})
        changed=prep.fast_update_file(str(root),path)
        assert changed['success'] and not changed['deterministic_updated'] and changed['content_hash']==digest(NEW)
        assert _ref(prep,root,path)[0]==digest(NEW)
        assert _source(prep,root,path)[1].startswith('def bravo_new')
        prep._set_project(str(root),phase='files'); assert prep._step_file_card(_row(prep,root))
        stored=_card(prep,root,path); assert stored and stored[0]==digest(NEW)
        assert 'alpha_old' not in stored[2]['symbols']
        assert 'alpha_old' not in stored[2]['keywords']
        assert stored[1]!='deterministic' # existing verified source/stub fallback
        assert not embed.inputs


def test_current_owned_file_card_preserves_no_source_slice_and_valid_empty(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch,extras=True) as (root,prep,rag,embed):
        path='stale.py'; file=root/path; engine=prep.deterministic
        file.write_bytes(OLD); actual=prep.fast_update_file(str(root),path); assert actual['deterministic_updated']
        monkeypatch.setattr(prep.repo_tools,'file_slice',lambda *a,**k: __import__('pytest').fail('current facts must not read source again'))
        prep._set_project(str(root),phase='files'); assert prep._step_file_card(_row(prep,root))
        stored=_card(prep,root,path); assert stored and stored[0]==digest(OLD) and stored[1]=='deterministic'
        assert 'alpha_old' in stored[2]['symbols'] and not embed.inputs
        empty='empty.py';(root/empty).write_bytes(b'')
        assert engine.update_file(str(root),empty,digest(b''))['success']
        assert engine.file_card(str(root),empty,expected_hash=digest(b''))['success'] is True
        assert engine.file_card(str(root),'missing.py',expected_hash=digest(b''))['success'] is False
        assert engine.file_card(str(root),'missing.py')['success'] is True # legacy direct semantics unchanged


def test_optional_actual_code_index_stale_current_and_unknown_receipts(tmp_path,monkeypatch):
    from local_ai_hub.code_index import CodeIndex
    from local_ai_hub.deterministic import DeterministicEngine
    from local_ai_hub.repo_tools import RepositoryTools
    base=tmp_path/'repo';base.mkdir();path='module.py';source=base/path;source.write_bytes(OLD)
    cfg={'server':{'state_dir':str(tmp_path/'state')}};repo=RepositoryTools(cfg);index=CodeIndex(cfg,repo);engine=DeterministicEngine(cfg,repo,code_index=index)
    try:
        assert index.update_file(str(base),path)['success'] and engine.update_file(str(base),path,digest(OLD))['success']
        assert 'alpha_old' in index.file_summary(str(base),path)['symbols'][0]['name']
        source.write_bytes(NEW);assert engine.update_file(str(base),path,digest(NEW))['success']
        ordinary=engine.file_card(str(base),path);assert 'alpha_old' in ordinary['card']['symbols'] and 'bravo_new' in ordinary['card']['symbols']
        statements=[];original=index._connect
        def traced(*a,**k):
            c=original(*a,**k);c.set_trace_callback(statements.append);return c
        monkeypatch.setattr(index,'_connect',traced)
        qualified=engine.file_card(str(base),path,expected_hash=digest(NEW))
        assert qualified['success'] and qualified['card']['symbols']==['bravo_new']
        assert not any('FROM symbols WHERE' in s for s in statements)
        assert index.update_file(str(base),path)['success']
        statements.clear();current=engine.file_card(str(base),path,expected_hash=digest(NEW))
        assert current==engine.file_card(str(base),path) and current['card']['symbols']==['bravo_new']
        assert any('FROM symbols WHERE' in s for s in statements)
        class UnverifiedOwner:
            def file_summary(self,*a,**k):raise AssertionError('unverified optional code index must not supply qualified facts')
        engine.code_index=UnverifiedOwner();assert engine.file_card(str(base),path,expected_hash=digest(NEW))['card']['symbols']==['bravo_new']
    finally:engine.close()


def test_deterministic_digest_and_facts_are_one_wal_snapshot(tmp_path,monkeypatch):
    from local_ai_hub.deterministic import DeterministicEngine
    from local_ai_hub.repo_tools import RepositoryTools
    base=tmp_path/'repo';base.mkdir();path='module.py';source=base/path;source.write_bytes(OLD)
    cfg={'server':{'state_dir':str(tmp_path/'state')}};repo=RepositoryTools(cfg);engine=DeterministicEngine(cfg,repo)
    try:
        assert engine.update_file(str(base),path,digest(OLD))['success']
        old=engine._connect;statements=[];fired=[]
        def traced(*a,**k):
            c=old(*a,**k)
            def observe(sql):
                statements.append(sql)
                if 'FROM facts WHERE root=' not in sql or fired:return
                with closing(old()) as writer,writer:
                    writer.execute('UPDATE files SET content_hash=? WHERE root=? AND path=?',(digest(NEW),str(base),path))
                    writer.execute("UPDATE facts SET name='bravo_new' WHERE root=? AND path=? AND kind='function'",(str(base),path))
                fired.append(True)
            c.set_trace_callback(observe);return c
        monkeypatch.setattr(engine,'_connect',traced)
        result=engine.file_card(str(base),path,expected_hash=digest(OLD))
        assert fired and result['success'] and result['card']['symbols']==['alpha_old']
        assert sum('FROM facts WHERE' in s or 'FROM files WHERE' in s for s in statements)==2
        assert engine.file_card(str(base),path,expected_hash=digest(NEW))['card']['symbols']==['bravo_new']
        assert not engine.file_card(str(base),path,expected_hash=digest(OLD))['success']
    finally:engine.close()


def test_code_index_digest_and_symbols_are_one_wal_snapshot(tmp_path,monkeypatch):
    from local_ai_hub.code_index import CodeIndex
    from local_ai_hub.repo_tools import RepositoryTools
    base=tmp_path/'repo';base.mkdir();path='module.py';source=base/path;source.write_bytes(OLD)
    cfg={'server':{'state_dir':str(tmp_path/'state')}};index=CodeIndex(cfg,RepositoryTools(cfg))
    assert index.update_file(str(base),path)['success']
    old=index._connect;fired=[];statements=[]
    def traced(*a,**k):
        c=old(*a,**k)
        def observe(sql):
            statements.append(sql)
            if 'FROM symbols WHERE root=' not in sql or fired:return
            with closing(old()) as writer,writer:
                writer.execute('UPDATE files SET content_hash=? WHERE root=? AND path=?',(digest(NEW),str(base),path))
                writer.execute("UPDATE symbols SET name='bravo_new' WHERE root=? AND path=?",(str(base),path))
            fired.append(True)
        c.set_trace_callback(observe);return c
    monkeypatch.setattr(index,'_connect',traced)
    result=index.file_summary(str(base),path,expected_hash=digest(OLD))
    assert fired and result['success'] and result['symbols'][0]['name']=='alpha_old' and result['content_hash']==digest(OLD)
    assert index.file_summary(str(base),path,expected_hash=digest(NEW))['symbols'][0]['name']=='bravo_new'
    assert not index.file_summary(str(base),path,expected_hash=digest(OLD))['success']
