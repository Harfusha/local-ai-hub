import hashlib
import os
from contextlib import closing

import pytest

from test_preprocess_rag_projection_loop import _build,_row,_ref,_source


def test_source_removed_after_read_is_not_published_to_lexical_index(tmp_path, monkeypatch):
    with _build(tmp_path, monkeypatch) as (root, prep, _rag, embed):
        path = "package.json"
        source = root / path
        with closing(prep._connect()) as con:
            con.execute("DELETE FROM source_index WHERE root=? AND path=?", (str(root), path))
            prep._delete_fts_rows(con, "root=? AND path=?", (str(root), path))
            con.commit()
        prep._set_project(str(root), phase="lexical", status="queued")
        read = prep.repo_tools._read_snapshot
        removed = []

        def remove_after_read(target, *args, **kwargs):
            result = read(target, *args, **kwargs)
            if target == source and not removed:
                source.unlink()
                removed.append(True)
            return result

        with monkeypatch.context() as m:
            m.setattr(prep, "ingest_cache", None)
            m.setattr(prep.repo_tools, "_read_snapshot", remove_after_read)
            prep._step_lexical(_row(prep, root))
        assert removed
        assert _source(prep, root, path) is None
        with closing(prep._connect()) as con:
            ref = con.execute(
                "SELECT needs_hash FROM file_refs WHERE root=? AND path=?", (str(root), path)
            ).fetchone()
        assert ref is None
        assert not embed.inputs


@pytest.mark.parametrize("directory", [True, False])
def test_lexical_read_distinguishes_directory_from_access_failure(tmp_path, monkeypatch, directory):
    with _build(tmp_path, monkeypatch) as (root, prep, _rag, embed):
        path = "package.json"
        source = root / path
        with closing(prep._connect()) as con:
            con.execute("DELETE FROM source_index WHERE root=? AND path=?", (str(root), path))
            prep._delete_fts_rows(con, "root=? AND path=?", (str(root), path))
            con.commit()
        prep._set_project(str(root), phase="lexical", status="queued")
        monkeypatch.setattr(prep, "ingest_cache", None)

        def unavailable(*args, **kwargs):
            raise PermissionError("fixture read denied")

        monkeypatch.setattr(prep.repo_tools, "_read_snapshot", unavailable)
        if directory:
            source.unlink()
            source.mkdir()
            assert prep._step_lexical(_row(prep, root))
            assert _ref(prep, root, path)[2] == 1
            assert prep._step_lexical(_row(prep, root))
            assert prep._step_hash(_row(prep, root)) is False
            assert _row(prep, root)["phase"] == "inventory"
        else:
            with pytest.raises(PermissionError):
                prep._step_lexical(_row(prep, root))
            assert _ref(prep, root, path)[2] == 0
        assert _source(prep, root, path) is None
        assert not embed.inputs


@pytest.mark.parametrize("signature_available", [True, False])
def test_cached_lexical_read_rechecks_replaced_source_before_publication(tmp_path, monkeypatch, signature_available):
    from local_ai_hub.preprocess_ingest import SinglePassIngestCache

    with _build(tmp_path, monkeypatch) as (root, prep, _rag, embed):
        path = "package.json"
        source = root / path
        before = source.stat()
        original = source.read_bytes()
        updated = original.replace(b"fixture-lib", b"changed-lib")
        assert updated != original and len(updated) == len(original)
        if not signature_available:
            monkeypatch.setattr(SinglePassIngestCache, "_source_signature", staticmethod(lambda *_: None))
        prep.ingest_cache = SinglePassIngestCache()
        old_hash = _ref(prep, root, path)[0]
        cached = prep.ingest_cache.get_or_ingest(root, path, prep.repo_tools, expected_hash=old_hash)
        assert cached.content_hash == old_hash
        with closing(prep._connect()) as con:
            con.execute("DELETE FROM source_index WHERE root=? AND path=?", (str(root), path))
            prep._delete_fts_rows(con, "root=? AND path=?", (str(root), path))
            con.commit()
        prep._set_project(str(root), phase="lexical", status="queued")
        replacement = root / "replacement.tmp"
        replacement.write_bytes(updated)
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        replacement.replace(source)
        assert prep._step_lexical(_row(prep, root))
        assert _source(prep, root, path) is None
        assert _ref(prep, root, path)[2] == 1
        assert prep._step_lexical(_row(prep, root))
        assert _row(prep, root)["phase"] == "hash"
        assert prep._step_hash(_row(prep, root))
        assert _ref(prep, root, path)[0] == hashlib.sha256(updated).hexdigest()
        assert not embed.inputs


def test_actual_failed_manifest_refresh_does_not_stamp_old_dependencies_under_new_lexical_digest(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        engine=prep.deterministic; path='package.json';source=root/path; old_hash=_ref(prep,root,path)[0]
        assert engine.refresh_manifests(str(root))['success']
        assert 'fixture-lib' in engine.lexical_projection(str(root),path)
        prep._set_project(str(root),phase='complete',status='complete',force_refresh=0)
        source.write_text('{"name":"fixture-project","scripts":{"test":"fresh-command"},"dependencies":{"fresh-lib":"2.0"}}\n',encoding='utf-8')
        new_hash=hashlib.sha256(source.read_bytes()).hexdigest();assert new_hash!=old_hash
        assert prep.request_project_inventory(str(root),content_recheck=True)
        assert prep._step_inventory(_row(prep,root))
        assert prep._step_hash(_row(prep,root)) and prep._step_hash(_row(prep,root))
        assert _ref(prep,root,path)[0]==new_hash and _source(prep,root,path) is None
        assert prep._step_code_index(_row(prep,root)) and _row(prep,root)['phase']=='deterministic'
        assert prep._step_deterministic(_row(prep,root))
        original=engine.repo_tools._read_snapshot
        def fail_manifest(p,*args,**kwargs):
            if p==source and kwargs.get('max_bytes')==engine.max_manifest_bytes:raise OSError('synthetic manifest unavailable')
            return original(p,*args,**kwargs)
        with monkeypatch.context() as m:
            m.setattr(engine.repo_tools,'_read_snapshot',fail_manifest)
            assert prep._step_deterministic(_row(prep,root)) and _row(prep,root)['phase']=='lexical'
        assert 'fixture-lib' in engine.lexical_projection(str(root),path) # historical path rows still retained
        assert prep._step_lexical(_row(prep,root))
        stored=_source(prep,root,path);assert stored and _ref(prep,root,path)[0]==new_hash
        assert 'fixture-lib' not in stored[1] and 'fresh-lib' in stored[1]
        assert not embed.inputs


def test_exact_manifest_projection_parity_caps_duplicate_last_wins_and_cold_warm(tmp_path,monkeypatch):
    import json
    from contextlib import closing
    from local_ai_hub.deterministic import DeterministicEngine
    from local_ai_hub.repo_tools import RepositoryTools
    base=tmp_path/'repo';base.mkdir(); cfg={'server':{'state_dir':str(tmp_path/'state')}}; engine=DeterministicEngine(cfg,RepositoryTools(cfg))
    path='package.json'; p=base/path
    p.write_text(json.dumps({'dependencies':{f'dep-{i:04}':str(i) for i in reversed(range(450))},'devDependencies':{'dep-0000':'dev'},'scripts':{f'run-{i:03}':f'cmd-{i}' for i in reversed(range(130))}}),encoding='utf-8')
    req='requirements.txt';q=base/req;q.write_text('zeta==1\nalpha==1\nzeta==2\n',encoding='utf-8')
    try:
        for file in (p,q):assert engine.update_file(str(base),file.name,hashlib.sha256(file.read_bytes()).hexdigest())['success']
        assert engine.refresh_manifests(str(base))['success']
        historical={file.name:engine.lexical_projection(str(base),file.name,500000) for file in (p,q)}
        assert historical[path].count('DEPENDENCY ')==400 and historical[path].count('SCRIPT ')==120
        assert 'DEPENDENCY zeta zeta==2' in historical[req] and 'DEPENDENCY zeta zeta==1' not in historical[req]
        observed=[];original=engine._connect
        def traced(*a,**k):
            c=original(*a,**k);c.set_trace_callback(observed.append);return c
        monkeypatch.setattr(engine,'_connect',traced)
        monkeypatch.setattr(engine.repo_tools,'_read_snapshot',lambda *a,**k: __import__('pytest').fail('projection must not reopen source'))
        for file in (p,q):
            h=hashlib.sha256(file.read_bytes()).hexdigest();engine._manifest_blob_l1.clear();observed.clear()
            assert engine.lexical_projection(str(base),file.name,500000,expected_hash=h)==historical[file.name]
            assert sum('FROM manifest_blobs WHERE' in s for s in observed)==1
            observed.clear()
            assert engine.lexical_projection(str(base),file.name,500000,expected_hash=h)==historical[file.name]
            assert sum('FROM facts WHERE' in s or 'FROM files WHERE' in s for s in observed)==2
            assert not any('FROM dependencies WHERE' in s or 'FROM scripts WHERE' in s or 'FROM manifest_blobs WHERE' in s for s in observed)
        # An actually different current facts owner digest is never projected.
        observed.clear(); assert engine.lexical_projection(str(base),path,expected_hash='0'*64) is None
        assert not any('FROM facts WHERE' in s for s in observed)
    finally:engine.close()


def test_manifest_blob_missing_malformed_oversized_and_known_empty_are_distinct(tmp_path,monkeypatch):
    from contextlib import closing
    from local_ai_hub.deterministic import DeterministicEngine
    from local_ai_hub.repo_tools import RepositoryTools
    import local_ai_hub.deterministic_build as module
    base=tmp_path/'repo';base.mkdir();cfg={'server':{'state_dir':str(tmp_path/'state')}};engine=DeterministicEngine(cfg,RepositoryTools(cfg))
    p=base/'package.json';p.write_text('{"dependencies":{"wide-dep":"'+'v'*100+'"}}',encoding='utf-8');h=hashlib.sha256(p.read_bytes()).hexdigest()
    try:
        assert engine.update_file(str(base),p.name,h)['success'] and engine.refresh_manifests(str(base))['success']
        assert engine.lexical_projection(str(base),p.name,expected_hash=h)
        with monkeypatch.context() as m:
            m.setattr(module,'_MANIFEST_PROJECTION_MAX_CHARS',60)
            assert engine.lexical_projection(str(base),p.name,expected_hash=h) is None # warm exact bound
            engine._manifest_blob_l1.clear()
            assert engine.lexical_projection(str(base),p.name,expected_hash=h) is None # cold same bound
        assert engine.lexical_projection(str(base),p.name,expected_hash=h)
        with closing(engine._connect()) as con,con:
            con.execute("UPDATE manifest_blobs SET deps_json='[\"abc\"]' WHERE content_hash=?",(h,))
        engine._manifest_blob_l1.clear();assert engine.lexical_projection(str(base),p.name,expected_hash=h) is None
        with closing(engine._connect()) as con,con:
            con.execute('DELETE FROM manifest_blobs WHERE content_hash=?',(h,))
        engine._manifest_blob_l1.clear();assert engine.lexical_projection(str(base),p.name,expected_hash=h) is None
        p.write_bytes(b'{}');fresh=hashlib.sha256(p.read_bytes()).hexdigest()
        assert engine.update_file(str(base),p.name,fresh)['success'] and engine.refresh_manifests(str(base))['success']
        assert engine.lexical_projection(str(base),p.name,expected_hash=fresh)=='PATH package.json'
    finally:engine.close()


def test_nonmanifest_declarative_projection_is_exact_facts_only(tmp_path,monkeypatch):
    from contextlib import closing
    from local_ai_hub.deterministic import DeterministicEngine
    from local_ai_hub.repo_tools import RepositoryTools
    base=tmp_path/'repo';base.mkdir();cfg={'server':{'state_dir':str(tmp_path/'state')}};engine=DeterministicEngine(cfg,RepositoryTools(cfg))
    p=base/'settings.json';p.write_text('{"setting":"fixture"}',encoding='utf-8');h=hashlib.sha256(p.read_bytes()).hexdigest()
    try:
        assert engine.update_file(str(base),p.name,h)['success']
        historical=engine.lexical_projection(str(base),p.name);assert historical and engine.lexical_projection(str(base),p.name,expected_hash=h)==historical
        with closing(engine._connect()) as con,con:
            con.execute('INSERT INTO dependencies VALUES(?,?,?,?,?)',(str(base),p.name,'foreign-stale','1','test'))
            con.execute('INSERT INTO scripts VALUES(?,?,?,?,?)',(str(base),p.name,'stale-script','stale-command','test'))
        assert 'foreign-stale' in engine.lexical_projection(str(base),p.name) # direct unchanged
        assert engine.lexical_projection(str(base),p.name,expected_hash=h)==historical
        assert engine.lexical_projection(str(base),'missing.json',expected_hash=h) is None
    finally:engine.close()


def test_lexical_fact_receipt_and_rows_are_one_actual_wal_snapshot(tmp_path,monkeypatch):
    from contextlib import closing
    from local_ai_hub.deterministic import DeterministicEngine
    from local_ai_hub.repo_tools import RepositoryTools
    base=tmp_path/'repo';base.mkdir();cfg={'server':{'state_dir':str(tmp_path/'state')}};engine=DeterministicEngine(cfg,RepositoryTools(cfg))
    p=base/'settings.json';p.write_text('{"setting":"fixture"}',encoding='utf-8');h=hashlib.sha256(p.read_bytes()).hexdigest();new='b'*64
    try:
        assert engine.update_file(str(base),p.name,h)['success']
        with closing(engine._connect()) as con,con:
            con.execute('INSERT INTO facts(root,path,kind,name,value,line) VALUES(?,?,?,?,?,?)',(str(base),p.name,'fixture','old_factual_symbol','old_value',1))
        old=engine._connect;fired=[]
        def traced(*a,**k):
            c=old(*a,**k)
            def observe(sql):
                if 'FROM facts WHERE root=' not in sql or fired:return
                with closing(old()) as writer,writer:
                    writer.execute('UPDATE files SET content_hash=? WHERE root=? AND path=?',(new,str(base),p.name))
                    writer.execute("UPDATE facts SET name='new_factual_symbol' WHERE root=? AND path=? AND kind='fixture'",(str(base),p.name))
                fired.append(True)
            c.set_trace_callback(observe);return c
        monkeypatch.setattr(engine,'_connect',traced)
        first=engine.lexical_projection(str(base),p.name,expected_hash=h)
        assert fired and first and 'old_factual_symbol' in first and 'new_factual_symbol' not in first
        assert engine.lexical_projection(str(base),p.name,expected_hash=h) is None
        assert 'new_factual_symbol' in engine.lexical_projection(str(base),p.name,expected_hash=new)
    finally:engine.close()
