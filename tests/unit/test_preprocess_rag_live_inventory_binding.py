import hashlib
import os
from contextlib import closing

import pytest
from local_ai_hub import rag_maintenance
from local_ai_hub.preprocess import _NonRetryablePreprocessingError
from test_preprocess_rag_projection_loop import _build,_capture,_ref,_row,_source


def _same_stat_edit(path, old, new):
    info=path.stat(); original=path.read_bytes(); changed=original.replace(old,new)
    assert original!=changed and len(original)==len(changed)
    path.write_bytes(changed);os.utime(path,ns=(info.st_atime_ns,info.st_mtime_ns))
    after=path.stat();assert (after.st_mtime_ns,after.st_size)==(info.st_mtime_ns,info.st_size)
    return hashlib.sha256(changed).hexdigest()


def test_legacy_backend_does_not_index_or_acknowledge_new_bytes_as_old_inventory(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        path=root/'package.json'; old_ref=_ref(prep,root,'package.json');prep.ingest_cache.invalidate('package.json',root=str(root))
        original=rag.index_paths_step; observed=[];progress=[]
        monkeypatch.setattr(prep,'_record_progress',lambda _root,count:progress.append(count))
        def race(*args,**kwargs):
            new=_same_stat_edit(path,b'fixture-project',b'changed-project');assert new!=old_ref[0]
            result=original(*args,**kwargs);observed.append((kwargs,result));return result
        monkeypatch.setattr(rag,'index_paths_step',race)
        assert prep._step_rag(_row(prep,root))
        kwargs,result=observed[0]
        assert kwargs['expected_source_sha256']=={'package.json':old_ref[0]}
        assert result['inventory_stale_paths']==['package.json'] and result['processed_paths']==[]
        assert result['processed_source_sha256']=={} and result['read_uncertain_paths']==['package.json']
        ref=_ref(prep,root,'package.json');assert ref[0]==old_ref[0] and ref[1] is None and ref[2]==1
        assert _source(prep,root,'package.json') is None and progress==[] and embed.inputs==[]
        workspace=_row(prep,root)['workspace'];assert not rag.indexed_paths(workspace=workspace,paths=['package.json'])
        with closing(rag._connect()) as con:
            assert rag._workspace_read_uncertain_paths(con,workspace)=={'package.json'}


def test_valid_sibling_uses_one_backend_read_and_no_repo_preread(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch,skip=True,extras=True) as (root,prep,rag,embed):
        old_refs={p:_ref(prep,root,p)[0] for p in ('active.py','stale.py')}
        original=rag.index_paths_step;observed=[];reads=[];verify=[];repo_reads=[]
        repo=prep.repo_tools._read_snapshot;reader=rag_maintenance._read_bounded_file;recheck=rag_maintenance._rag_source_still_current
        monkeypatch.setattr(prep.repo_tools,'_read_snapshot',lambda p,*a,**k:(repo_reads.append(p.name),repo(p,*a,**k))[1])
        monkeypatch.setattr(rag_maintenance,'_read_bounded_file',lambda p,*a,**k:(reads.append(p.name),reader(p,*a,**k))[1])
        def verify_source(*args,**kwargs):
            verify.append((args,kwargs));return recheck(*args,**kwargs)
        monkeypatch.setattr(rag_maintenance,'_rag_source_still_current',verify_source)
        def race(*args,**kwargs):
            _same_stat_edit(root/'stale.py',b'= 2',b'= 8')
            result=original(*args,**kwargs);observed.append((kwargs,result));return result
        monkeypatch.setattr(rag,'index_paths_step',race)
        assert prep._step_rag(_row(prep,root));kwargs,result=observed[0]
        assert kwargs['expected_source_sha256']==old_refs
        assert result['inventory_stale_paths']==['stale.py'] and result['processed_paths']==['active.py']
        assert result['processed_source_sha256']=={'active.py':old_refs['active.py']}
        assert sorted(reads)==['active.py','stale.py'] and repo_reads==[]
        # The single backend read is distinct from revalidation at both
        # transaction entry and the final pre-commit boundary.
        assert len(verify) == 2
        assert verify[0] == verify[1]
        args, identity = verify[0]
        assert args == (root.resolve(), "active.py")
        assert identity["expected_sha256"] == old_refs["active.py"]
        active_stat = (root / "active.py").stat()
        assert identity["expected_size"] == active_stat.st_size
        assert identity["expected_mtime_ns"] == active_stat.st_mtime_ns
        assert len(embed.inputs)==1 and 'active_fixture' in embed.inputs[0]
        current=_ref(prep,root,'active.py');stale=_ref(prep,root,'stale.py')
        assert current[0]==current[1]==old_refs['active.py'] and current[2]==0
        assert stale[0]==old_refs['stale.py'] and stale[1] is None and stale[2]==1
        assert _source(prep,root,'stale.py') is None


@pytest.mark.parametrize('bad',[{}, {'other.py':'a'*64}, {'package.json':'bad'}, {'package.json':'a'*64,'extra.py':'b'*64}])
def test_expected_source_contract_rejects_malformed_or_foreign_keys_before_read(tmp_path,monkeypatch,bad):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        monkeypatch.setattr(rag_maintenance,'_read_bounded_file',lambda *a,**k:pytest.fail('invalid binding must not open source'))
        workspace=_row(prep,root)['workspace']
        result=rag.index_paths_step(str(root),workspace=workspace,paths=['package.json'],expected_source_sha256=bad)
        assert not result['success'] and result['error_code']=='invalid_inventory_source_binding'
        assert result['operation_not_started'] is True and embed.inputs==[]


@pytest.mark.parametrize('absent',[False,True])
def test_actual_store_receipt_missing_or_foreign_digest_cannot_mark_ref_synced(tmp_path,monkeypatch,absent):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        prior=_ref(prep,root,'package.json');original=rag.index_paths_step
        def corrupt(*a,**k):
            result=original(*a,**k); assert result['success'] and result['processed_paths']==['package.json']
            if absent:result.pop('processed_source_sha256',None)
            else:result['processed_source_sha256']={'package.json':'0'*64}
            return result
        monkeypatch.setattr(rag,'index_paths_step',corrupt)
        with pytest.raises(_NonRetryablePreprocessingError) as err:prep._step_rag(_row(prep,root))
        assert err.value.error_code=='rag_outcome_unknown' and _ref(prep,root,'package.json')==prior


def test_expected_binding_final_publish_rechecks_exact_sha256_after_embedding(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        path=root/'package.json';old=_ref(prep,root,'package.json')[0];original=embed.embed
        def race(texts,**kwargs):
            result=original(texts,**kwargs);_same_stat_edit(path,b'fixture-project',b'changed-project');return result
        monkeypatch.setattr(embed,'embed',race)
        result=rag.index_paths_step(str(root),workspace=_row(prep,root)['workspace'],paths=['package.json'],
                                    expected_source_sha256={'package.json':old})
        assert not result['success'] and result['error']=='source_changed_before_publish'
        assert result['stale_source_paths']==['package.json'] and len(embed.inputs)==1
        assert not rag.indexed_paths(workspace=_row(prep,root)['workspace'],paths=['package.json'])


@pytest.mark.parametrize('bad_path',['../escape.py','/absolute.py','C:drive.py','./alias.py','folder//file.py','bad\x00name.py'])
def test_expected_binding_refuses_noncanonical_requested_path(tmp_path,monkeypatch,bad_path):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        monkeypatch.setattr(rag_maintenance,'_read_bounded_file',lambda *a,**k:pytest.fail('invalid path must not read'))
        result=rag.index_paths_step(str(root),workspace=_row(prep,root)['workspace'],paths=[bad_path],
                                    expected_source_sha256={bad_path:'a'*64})
        assert result['error_code']=='invalid_inventory_source_binding' and result['operation_not_started']
        assert embed.inputs==[]


def test_existing_identity_retry_retains_expected_source_map_and_never_acks_changed_file(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        one=root/'one.py';two=root/'two.py';one.write_bytes(b'old_fixture = 1\n');two.write_bytes(b'second_fixture = 2\n')
        expected={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (one,two)}
        owner=embed.embed;calls=[]
        def switching(texts,**kwargs):
            calls.append(tuple(texts));result=owner(texts,**kwargs)
            if len(calls)==1:
                _same_stat_edit(one,b'old_fixture',b'new_fixture')
            space='space-b' if len(calls)==1 else 'space-c'
            result['space_id']=result['embedding_space_id']=space
            return result
        monkeypatch.setattr(embed,'embed',switching)
        index=rag.index_paths_step;receipts=[]
        def capture(*args,**kwargs):
            receipts.append(kwargs.get('expected_source_sha256'));return index(*args,**kwargs)
        monkeypatch.setattr(rag,'index_paths_step',capture)
        result=rag.index_paths_step(str(root),workspace=_row(prep,root)['workspace'],paths=['one.py','two.py'],
                                    expected_source_sha256=expected,document_languages={'one.py':'en','two.py':'cs'})
        assert result['success'] and receipts==[expected,expected]
        assert result['inventory_stale_paths']==['one.py'] and result['processed_paths']==['two.py']
        assert result['processed_source_sha256']=={'two.py':expected['two.py']}
        assert len(calls)==3 and all('new_fixture' not in text for batch in calls for text in batch)


def test_backend_copies_expected_binding_before_live_reader_callback(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        path=root/'package.json';old=_ref(prep,root,'package.json')[0]
        expected={'package.json':old};requested=['package.json'];reader=rag_maintenance._read_bounded_file
        def mutate(p,*a,**k):
            new=_same_stat_edit(path,b'fixture-project',b'changed-project')
            expected['package.json']=new;requested.append('foreign.py')
            return reader(p,*a,**k)
        monkeypatch.setattr(rag_maintenance,'_read_bounded_file',mutate)
        result=rag.index_paths_step(str(root),workspace=_row(prep,root)['workspace'],paths=requested,
                                    expected_source_sha256=expected)
        assert result['success'] and result['inventory_stale_paths']==['package.json']
        assert result['processed_source_sha256']=={} and embed.inputs==[]


def test_preprocessor_receipt_uses_immutable_selected_inventory_not_adapter_mutation(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        path=root/'package.json';prior=_ref(prep,root,'package.json');original=rag.index_paths_step
        prep.ingest_cache.invalidate('package.json',root=str(root))
        def corrupt(*args,**kwargs):
            new=_same_stat_edit(path,b'fixture-project',b'changed-project')
            kwargs['expected_source_sha256']['package.json']=new
            result=original(*args,**kwargs)
            assert result['processed_source_sha256']=={'package.json':new}
            return result
        monkeypatch.setattr(rag,'index_paths_step',corrupt)
        with pytest.raises(_NonRetryablePreprocessingError) as err:prep._step_rag(_row(prep,root))
        assert err.value.error_code=='rag_outcome_unknown' and _ref(prep,root,'package.json')==prior
