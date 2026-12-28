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
        def select(root,*,prefix_limit):
            seen.append(prefix_limit);result=old(root,prefix_limit=prefix_limit)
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
