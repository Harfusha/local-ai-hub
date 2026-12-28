import hashlib
import json
import sqlite3
import threading
from contextlib import closing,contextmanager
from local_ai_hub.preprocess import ProjectPreprocessor,PREPROCESS_ANALYZER_VERSION
from local_ai_hub.preprocess_card_store import path_file_card_key


def dg(s):return hashlib.sha256(s.encode()).hexdigest()

@contextmanager
def _prep(tmp_path):
    root=str(tmp_path/'repo');db=tmp_path/'state.sqlite3'
    with closing(sqlite3.connect(db)) as c,c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT,PRIMARY KEY(root,path));
        CREATE TABLE content_cards(card_key TEXT PRIMARY KEY,content_hash TEXT,model TEXT,analyzer_version TEXT,card_json TEXT);
        CREATE TABLE module_cards(root TEXT,module TEXT,revision_hash TEXT,card_json TEXT,updated_at REAL,PRIMARY KEY(root,module));''')
    prep=object.__new__(ProjectPreprocessor);prep.cfg={'module_max_files':2,'disable_llm_card_synthesis':True};prep.config={'background_gpu':{'module_batch_size':4}};prep._db_lock=threading.RLock();prep._stats_lock=threading.RLock();prep._stats={};prep.deterministic=None;prep.background_gpu=None;prep._configured_preprocessing_model=lambda:None
    stats={'selects':[],'rows':0,'bytes':0,'opens':0}
    def conn():
        stats['opens']+=1;c=sqlite3.connect(db)
        def factory(cur,row):
            for i,column in enumerate(cur.description):
                if column[0]=='card_json' and isinstance(row[i],str):stats['rows']+=1;stats['bytes']+=len(row[i])
            return sqlite3.Row(cur,row)
        c.row_factory=factory;c.set_trace_callback(lambda q:stats['selects'].append(q) if q.lstrip().upper().startswith('SELECT') else None);return c
    prep._connect=conn;prep._set_project=lambda *a,**k:None
    def seed(path,*,model='fixture-llm',digest=None,key=None,card=None,version=PREPROCESS_ANALYZER_VERSION):
        digest=digest or dg(path);key=key or (path_file_card_key(digest,model,root,path) if model in {'deterministic','deterministic-stub','deterministic-barrel'} else dg('card:'+path))
        if card is None:card=json.dumps({'purpose':path,'symbols':[path],'dependencies':[path],'epistemic_class':'deterministic_fact'})
        with closing(sqlite3.connect(db)) as c,c:
            c.execute('INSERT OR REPLACE INTO content_cards VALUES(?,?,?,?,?)',(key,digest,model,version,card))
            c.execute('INSERT OR REPLACE INTO file_refs VALUES(?,?,?,?)',(root,path,digest,key))
        return key
    yield prep,root,db,stats,seed


def _by_module(rows):return {module:(rev,cards) for module,rev,cards in rows}

def _clear(stats):stats.update(selects=[],rows=0,bytes=0,opens=0)


def test_exact_prefix_revision_and_cards_keep_all_paths_and_hashes(tmp_path):
    with _prep(tmp_path) as (prep,root,db,stats,seed):
        shared=seed('a/a.py',card='{"purpose":"shared"}')
        seed('a/b.py',model='deterministic-stub',version='old',card='{"epistemic_class":"deterministic_fact","symbols":["stub"]}')
        tail=seed('a/c.py');seed('a/d.py',model='deterministic',key='wrong-path-key')
        seed('b/a.py',key=shared,digest=dg('a/a.py'),card='{"purpose":"shared"}')
        seed('b/b.py',card='{broken');seed('b/c.py',card='[]')
        seed('top.py',model='deterministic')
        direct=_by_module(prep._modules_needing_card(root));assert len(direct['a'][1])==3 and len(direct['b'][1])==3
        assert direct['a'][1][1]['card']['epistemic_class']=='unknown'
        _clear(stats);actual=_by_module(prep._modules_needing_card(root,prefix_limit=2));assert set(actual)==set(direct)
        assert all(actual[m]==(direct[m][0],direct[m][1][:2]) for m in direct)
        assert stats['opens']==1 and stats['rows']==8 # small root fits original joined probe
        assert len(stats['selects'])==2 and not any('SELECT card_key,card_json' in q for q in stats['selects'])
        # A non-prefix card JSON revision is deliberately not in the module
        # revision, but every file identity including outside the cap is.
        with closing(sqlite3.connect(db)) as c,c:c.execute('UPDATE content_cards SET card_json=? WHERE card_key=?',('{"purpose":"changed tail"}',tail))
        assert _by_module(prep._modules_needing_card(root,prefix_limit=2))['a'][0]==actual['a'][0]
        with closing(sqlite3.connect(db)) as c,c:c.execute('UPDATE file_refs SET content_hash=? WHERE root=? AND path=?',(dg('new tail'),root,'a/c.py'))
        assert _by_module(prep._modules_needing_card(root,prefix_limit=2))['a'][0]!=actual['a'][0]
        # Preserve Python's previous zero/negative cap behavior (including
        # unusual negative slicing rather than silently truncating differently).
        for limit in (0,-1):
            prep.cfg['module_max_files']=limit;full=_by_module(prep._modules_needing_card(root));bounded=_by_module(prep._modules_needing_card(root,prefix_limit=limit))
            for m in full:assert bounded[m][0]==full[m][0] and bounded[m][1][:limit]==full[m][1][:limit]


def test_prefix_metadata_and_card_payload_use_one_real_wal_snapshot(tmp_path,monkeypatch):
    with _prep(tmp_path) as (prep,root,db,stats,seed):
        for i in range(70):seed(f'a/file-{i:03}.py') # force actual metadata suffix and missing prefix lookup
        key=seed('src/a.py',card='{"purpose":"old current"}');seed('src/b.py')
        direct=_by_module(prep._modules_needing_card(root))['src'];original=prep._connect;fired=[]
        def traced():
            c=original()
            def observe(q):
                if 'SELECT card_key,card_json' not in q or fired:return
                with closing(sqlite3.connect(db)) as writer,writer:
                    writer.execute('UPDATE content_cards SET card_json=? WHERE card_key=?',('{"purpose":"new current"}',key))
                fired.append(True)
            c.set_trace_callback(observe);return c
        monkeypatch.setattr(prep,'_connect',traced)
        old=_by_module(prep._modules_needing_card(root,prefix_limit=2))['src']
        assert fired and old==direct and old[1][0]['card']['purpose']=='old current'
        new=_by_module(prep._modules_needing_card(root,prefix_limit=2))['src']
        assert new[0]!=old[0] and new[1][0]['card']['purpose']=='new current'


def test_actual_worker_pins_same_prefix_for_revision_and_generation(tmp_path,monkeypatch):
    with _prep(tmp_path) as (prep,root,db,stats,seed):
        for i in range(5):seed(f'src/file-{i}.py')
        expected=_by_module(prep._modules_needing_card(root))['src'][0];old=prep._modules_needing_card;seen=[]
        def select(root,*,prefix_limit,needed_limit):
            assert needed_limit==4
            seen.append(prefix_limit);result=old(root,prefix_limit=prefix_limit,needed_limit=needed_limit)
            prep.cfg['module_max_files']=5 # config drift after exact revision selection
            return result
        monkeypatch.setattr(prep,'_modules_needing_card',select)
        assert prep._step_module({'root':root,'phase':'modules'});assert seen==[2]
        with closing(sqlite3.connect(db)) as c:
            row=c.execute('SELECT revision_hash,card_json FROM module_cards WHERE root=? AND module=?',(root,'src')).fetchone()
        assert row[0]==expected and '2 files' in json.loads(row[1])['purpose']


def test_large_hybrid_keyset_prefix_dedup_never_refetches_probe_rows(tmp_path):
    with _prep(tmp_path) as (prep,root,db,stats,seed):
        shared=seed('a/a.py',card='{"purpose":"shared"}')
        for i in range(80):seed(f'a/file-{i:03}.py' if i%2==0 else f'a\\file-{i:03}.py')
        seed('b/a.py',key=shared,digest=dg('a/a.py'),card='{"purpose":"shared"}')
        seed('b/b.py');seed('b/c.py');seed('z.py',model='deterministic')
        full=_by_module(prep._modules_needing_card(root));assert len(full['a'][1])==81 and len(full['b'][1])==3
        _clear(stats);actual=_by_module(prep._modules_needing_card(root,prefix_limit=2))
        assert all(actual[m]==(full[m][0],full[m][1][:2]) for m in full)
        # 65 complete probe rows, only b/b and z missing exact selected keys;
        # shared b/a is already in probe, suffix a tail never refetched.
        assert stats['opens']==1 and stats['rows']==67
        assert len(stats['selects'])==4 and any('f.path>' in q for q in stats['selects'])
        assert sum('SELECT card_key,card_json' in q for q in stats['selects'])==1


def test_changed_module_limit_keeps_sorted_revision_prefix_and_same_sql(tmp_path, monkeypatch):
    from local_ai_hub import preprocess
    with _prep(tmp_path) as (prep,root,db,stats,seed):
        # Exercise the actual metadata-only suffix and path-sensitive
        # admission, plus shared/malformed cards and all-file revision hashes.
        shared=seed('m00/0.py',card='{"purpose":"shared"}')
        for module in range(12):
            for j in range(7):
                path=f'm{module:02}/{j}.py'
                if path=='m00/0.py':
                    continue
                if path=='m01/0.py':
                    seed(path,key=shared,digest=dg('m00/0.py'),card='{"purpose":"shared"}')
                elif path=='m03/0.py':
                    seed(path,model='deterministic',key='wrong-path-key')
                elif path=='m04/0.py':
                    seed(path,card='{broken')
                elif path=='m07/0.py':
                    seed(path,model='deterministic-stub',version='old',
                         card='{"epistemic_class":"deterministic_fact"}')
                else:
                    seed(path)
        # Three earlier current modules, in between needed ones, must not
        # consume slots. A persisted stale revision remains needed.
        full=prep._modules_needing_card(root,prefix_limit=2)
        by_module=_by_module(full)
        for name in ('m00','m02','m03'):
            prep._store_module_card(root,name,by_module[name][0],{'stored':True})
        prep._store_module_card(root,'m05','stale',{'stored':True})
        _clear(stats)
        expected=prep._modules_needing_card(root,prefix_limit=2)
        old_stats=dict(stats,selects=list(stats['selects']))
        assert [x[0] for x in expected[:3]]==['m01','m04','m05']
        original_hash=preprocess.stable_hash;original_loads=preprocess.json.loads
        revision_modules=[];parsed=[]
        def tracked_hash(value):
            if isinstance(value,dict) and {'files','cards','synthesis_disabled'}<=value.keys():
                revision_modules.append(value['files'][0][0].split('/')[0])
            return original_hash(value)
        def tracked_loads(value,*args,**kwargs):
            parsed.append(value)
            return original_loads(value,*args,**kwargs)
        monkeypatch.setattr(preprocess,'stable_hash',tracked_hash)
        monkeypatch.setattr(preprocess.json,'loads',tracked_loads)
        _clear(stats)
        actual=prep._modules_needing_card(root,prefix_limit=2,needed_limit=3)
        assert actual==expected[:3]
        assert revision_modules==[f'm{i:02}' for i in range(6)]
        assert len(parsed)==12
        assert stats==old_stats # same exact joined probe, suffix, and key reads
        # No remembered selection: new metadata changes the already-current
        # earlier module even when its changed file is outside the card cap.
        with closing(sqlite3.connect(db)) as con,con:
            con.execute('UPDATE file_refs SET content_hash=? WHERE root=? AND path=?',
                        (dg('changed-tail'),root,'m00/6.py'))
        current=prep._modules_needing_card(root,prefix_limit=2,needed_limit=1)
        assert current[0][0]=='m00' and current[0][1]!=by_module['m00'][0]


def test_needed_limit_preserves_zero_negative_card_caps_and_unbounded_callers(tmp_path):
    with _prep(tmp_path) as (prep,root,db,stats,seed):
        for module in range(6):
            for j in range(3):seed(f'm{module}/{j}.py')
        for card_limit in (0,-1,2):
            expected=prep._modules_needing_card(root,prefix_limit=card_limit)
            assert len(expected)==6
            assert prep._modules_needing_card(root,prefix_limit=card_limit,needed_limit=2)==expected[:2]
            assert prep._modules_needing_card(root,prefix_limit=card_limit,needed_limit=99)==expected
            assert prep._modules_needing_card(root,prefix_limit=card_limit)==expected
        _clear(stats)
        assert prep._modules_needing_card(root,prefix_limit=2,needed_limit=0)==[]
        assert stats['opens']==0


def _fake_model_module_worker(prep,batch_size):
    from types import SimpleNamespace
    prep.cfg.update(disable_llm_card_synthesis=False,prefer_deterministic_modules=False)
    prep.config={'background_gpu':{'module_batch_size':batch_size}}
    prep._configured_preprocessing_model=lambda:'qwen3.5:4b-q4_K_M'
    prep._stats['module_generations']=0
    tasks=[]
    def generate_many(rows,**kwargs):
        assert kwargs=={'preprocessing':True}
        tasks.extend(rows)
        return [{'success':True,'data':{'purpose':'synthetic receipt'}} for _ in rows]
    prep.background_gpu=SimpleNamespace(ready=lambda:True,generate_many=generate_many)
    return tasks


def test_actual_worker_dispatches_only_changed_prefix_and_finishes_replay(tmp_path,monkeypatch):
    from local_ai_hub import preprocess
    with _prep(tmp_path) as (prep,root,db,stats,seed):
        tasks=_fake_model_module_worker(prep,3)
        for module in range(10):
            for j in range(5):seed(f'm{module:02}/{j}.py')
        expected=prep._modules_needing_card(root,prefix_limit=2)
        # Exact prompt data corresponding to the legacy unbounded projection.
        expected_prompts=[
            f"MODULE: {name}\nFILE CARDS:\n"+preprocess.json_dumps(
                [{'path':x['path'],**x['card']} for x in cards[:2]],ensure_ascii=False)[:30000]
            for name,_,cards in expected]
        orig=preprocess.stable_hash;hash_counts=[]
        def counted_hash(value):
            if isinstance(value,dict) and {'files','cards','synthesis_disabled'}<=value.keys():
                hash_counts.append(value['files'][0][0].split('/')[0])
            return orig(value)
        monkeypatch.setattr(preprocess,'stable_hash',counted_hash)
        transitions=[];prep._set_project=lambda _root,**kw:transitions.append(kw)
        steps=[]
        for _ in range(5):
            hash_counts.clear()
            before=len(tasks)
            assert prep._step_module({'root':root,'phase':'modules'})
            steps.append((len(tasks)-before,len(hash_counts)))
        assert steps==[(3,3),(3,6),(3,9),(1,10),(0,10)]
        assert [task['prompt'] for task in tasks]==expected_prompts
        assert transitions==[{'phase':'project'}]
        with closing(sqlite3.connect(db)) as con:
            rows=con.execute('SELECT module,revision_hash,card_json FROM module_cards ORDER BY module').fetchall()
        assert [(name,revision) for name,revision,_ in rows]==[(name,revision) for name,revision,_ in expected]
        assert all(json.loads(raw)=={'purpose':'synthetic receipt','epistemic_class':'llm_draft'} for _,_,raw in rows)


def test_empty_work_keeps_phase_transition_even_with_invalid_batch_config(tmp_path):
    import pytest
    with _prep(tmp_path) as (prep,root,db,stats,seed):
        prep.config={'background_gpu':{'module_batch_size':'invalid'}}
        transitions=[];prep._set_project=lambda _root,**kw:transitions.append(kw)
        assert prep._step_module({'root':root,'phase':'modules'})
        assert transitions==[{'phase':'project'}]
        seed('src/active.py')
        with pytest.raises(ValueError):
            prep._step_module({'root':root,'phase':'modules'})
        with closing(sqlite3.connect(db)) as con:
            assert con.execute('SELECT COUNT(*) FROM module_cards').fetchone()==(0,)
        assert transitions==[{'phase':'project'}]


def test_legacy_zero_batch_still_clamps_one_and_reduced_current_cap_is_respected(tmp_path,monkeypatch):
    with _prep(tmp_path) as (prep,root,db,stats,seed):
        tasks=_fake_model_module_worker(prep,0)
        for module in range(7):seed(f'm{module}/source.py')
        assert prep._step_module({'root':root,'phase':'modules'})
        assert len(tasks)==1
        prep.config['background_gpu']['module_batch_size']=4
        orig=prep._modules_needing_card
        def select(root,*,prefix_limit,needed_limit):
            assert needed_limit==4
            result=orig(root,prefix_limit=prefix_limit,needed_limit=needed_limit)
            prep.config['background_gpu']['module_batch_size']=2
            return result
        monkeypatch.setattr(prep,'_modules_needing_card',select)
        assert prep._step_module({'root':root,'phase':'modules'})
        assert [task['prompt'].splitlines()[0] for task in tasks]==['MODULE: m0','MODULE: m1','MODULE: m2']


def test_increased_batch_limit_uses_next_fresh_snapshot_without_second_select(tmp_path,monkeypatch):
    with _prep(tmp_path) as (prep,root,db,stats,seed):
        tasks=_fake_model_module_worker(prep,2)
        for module in range(7):seed(f'm{module}/source.py')
        orig=prep._modules_needing_card;selected=[]
        def select(root,*,prefix_limit,needed_limit):
            selected.append(needed_limit)
            result=orig(root,prefix_limit=prefix_limit,needed_limit=needed_limit)
            prep.config['background_gpu']['module_batch_size']=4
            return result
        monkeypatch.setattr(prep,'_modules_needing_card',select)
        assert prep._step_module({'root':root,'phase':'modules'})
        assert selected==[2] and len(tasks)==2
        assert prep._step_module({'root':root,'phase':'modules'})
        assert selected==[2,4] and len(tasks)==6
        assert [task['prompt'].splitlines()[0] for task in tasks]==[f'MODULE: m{i}' for i in range(6)]
