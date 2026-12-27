from contextlib import closing
from unittest.mock import MagicMock

import pytest
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.project_config import resolve_project_context


def _prep(tmp_path):
    root=tmp_path/'repo';root.mkdir();(root/'private').mkdir();(root/'private'/'sensitive.py').write_text('private_fixture = 1\n',encoding='utf-8');(root/'public.py').write_text('public_fixture = 2\n',encoding='utf-8')
    cfg={'server':{'state_dir':str(tmp_path/'state')},'preprocessing':{'enabled':False}}
    repo=RepositoryTools(cfg);rag=MagicMock();rag.workspace_id.return_value='workspace'
    prep=ProjectPreprocessor(cfg,services=MagicMock(),rag=rag,scheduler=MagicMock(),runtime=MagicMock(),repo_tools=repo);prep.enabled=True;prep._yield=lambda:False
    assert prep.register(str(root))['success']
    return root,prep


def _row(prep,root):
    with closing(prep._connect()) as con:return dict(con.execute('SELECT * FROM projects WHERE root=?',(str(root),)).fetchone())


def _refs(prep,root):
    with closing(prep._connect()) as con:return [dict(r) for r in con.execute('SELECT * FROM file_refs WHERE root=? ORDER BY path',(str(root),)).fetchall()]


def _assert_wait(prep,root,reason,prior_refs=None):
    row=_row(prep,root)
    assert row['phase']=='inventory' and row['status']=='queued' and row['force_refresh']==0
    assert row['inventory_request_generation']>row['inventory_completed_generation'] and row['inventory_content_recheck_generation']==0
    assert row['last_error']==reason and row['retry_after']>0
    assert _refs(prep,root)==(prior_refs if prior_refs is not None else [])


def _exclude(root):
    (root/'.local-ai.toml').write_text('exclude_paths = ["private/**"]\n',encoding='utf-8')


def test_policy_drift_during_actual_inventory_never_publishes_old_scope(tmp_path,monkeypatch):
    root,prep=_prep(tmp_path)
    try:
        initial=_row(prep,root);old=prep.repo_tools.file_inventory
        def drift(*a,**k):
            result=old(*a,**k);_exclude(root);return result
        monkeypatch.setattr(prep.repo_tools,'file_inventory',drift)
        assert prep._step_inventory(initial) is False
        _assert_wait(prep,root,'project_policy_changed_during_inventory')
        monkeypatch.setattr(prep.repo_tools,'file_inventory',old)
        assert prep._step_inventory(_row(prep,root))
        refs=_refs(prep,root);assert [r['path'] for r in refs]==['public.py']
        assert _row(prep,root)['inventory_completed_generation']==_row(prep,root)['inventory_request_generation']
        assert _row(prep,root)['last_error'] is None
    finally:prep.close()


def test_policy_drift_during_filter_after_second_resolution_never_writes_refs(tmp_path,monkeypatch):
    root,prep=_prep(tmp_path)
    try:
        old=prep._project_path_allowed;changed=[]
        def drift(*a,**k):
            if not changed:changed.append(True);_exclude(root)
            return old(*a,**k)
        monkeypatch.setattr(prep,'_project_path_allowed',drift)
        assert prep._step_inventory(_row(prep,root)) is False
        assert changed==[True]
        _assert_wait(prep,root,'project_policy_changed_during_inventory')
    finally:prep.close()


@pytest.mark.parametrize('point',['before_scan','after_scan'])
def test_malformed_policy_never_falls_back_to_defaults_even_if_same_digest(tmp_path,monkeypatch,point):
    root,prep=_prep(tmp_path)
    try:
        old=prep.repo_tools.file_inventory;scans=[]
        default_digest=resolve_project_context(root,prep.state_dir).config_digest
        def malformed():
            (root/'.local-ai.toml').write_text('[invalid syntax\n',encoding='utf-8')
            ctx=resolve_project_context(root,prep.state_dir)
            assert ctx.resolution.error_codes and ctx.config_digest==default_digest
        if point=='before_scan':malformed()
        def scan(*a,**k):
            scans.append(1)
            result=old(*a,**k)
            if point=='after_scan':malformed()
            return result
        monkeypatch.setattr(prep.repo_tools,'file_inventory',scan)
        assert prep._step_inventory(_row(prep,root)) is False
        _assert_wait(prep,root,'project_policy_unavailable')
        assert len(scans)==(0 if point=='before_scan' else 1)
    finally:prep.close()


def test_equivalent_policy_comment_change_during_scan_keeps_valid_inventory(tmp_path,monkeypatch):
    root,prep=_prep(tmp_path)
    try:
        _exclude(root);old=prep.repo_tools.file_inventory
        def comment(*a,**k):
            result=old(*a,**k)
            (root/'.local-ai.toml').write_text('# no policy change\nexclude_paths = ["private/**"]\n',encoding='utf-8')
            return result
        monkeypatch.setattr(prep.repo_tools,'file_inventory',comment)
        before=_row(prep,root)
        assert prep._step_inventory(before)
        assert [ref['path'] for ref in _refs(prep,root)]==['public.py']
        row=_row(prep,root);assert row['inventory_request_generation']==before['inventory_request_generation'] and row['last_error'] is None
    finally:prep.close()


def test_policy_drift_preserves_existing_refs_and_pending_failed_writer_for_full_retry(tmp_path,monkeypatch):
    root,prep=_prep(tmp_path)
    try:
        assert prep._step_inventory(_row(prep,root));prior=_refs(prep,root)
        prep._set_project(str(root),phase='inventory',status='running',last_complete_at=1)
        old=prep.repo_tools.file_inventory
        def drift(*a,**k):
            result=old(*a,**k);_exclude(root);return result
        monkeypatch.setattr(prep.repo_tools,'file_inventory',drift)
        writer=prep._write_retry;calls=[]
        def fail_first_write(operation,**kwargs):
            calls.append(1)
            if len(calls)==1:raise RuntimeError('synthetic writer failure')
            return writer(operation,**kwargs)
        monkeypatch.setattr(prep,'_write_retry',fail_first_write)
        assert prep._step_inventory(_row(prep,root)) is False
        assert _refs(prep,root)==prior and prep._pending_inventory_requests[str(root)]==1
        assert _row(prep,root)['force_refresh']==0
        monkeypatch.setattr(prep,'_write_retry',writer);monkeypatch.setattr(prep.repo_tools,'file_inventory',old)
        prep._dirty_paths[str(root)]={'public.py'}
        monkeypatch.setattr(prep,'_step_incremental_inventory',lambda *a,**k:pytest.fail('pending policy drift needs full inventory'))
        prep._next_cpu_project()
        assert prep._step_inventory(_row(prep,root))
        assert [ref['path'] for ref in _refs(prep,root)]==['public.py']
        assert not prep._pending_inventory_requests
    finally:prep.close()


@pytest.mark.parametrize('bad',['absent','wrong_root','unknown_signature','unknown_digest'])
def test_unverified_policy_authority_never_indexes_defaults(tmp_path,monkeypatch,bad):
    from types import SimpleNamespace
    root,prep=_prep(tmp_path)
    try:
        api,context=prep._project_config_context(str(root))
        values={'root':context.root,'settings':context.settings,'config_digest':context.config_digest,'resolution':context.resolution,'config_is_current':context.config_is_current}
        if bad=='absent':fake=None
        elif bad=='wrong_root':fake=SimpleNamespace(**{**values,'root':tmp_path/'other'})
        elif bad=='unknown_signature':fake=SimpleNamespace(**{**values,'config_is_current':None})
        else:fake=SimpleNamespace(**{**values,'config_digest':''})
        monkeypatch.setattr(prep,'_project_config_context',lambda root:(api,fake))
        monkeypatch.setattr(prep.repo_tools,'file_inventory',lambda *a,**k:pytest.fail('unknown project policy must not scan'))
        assert prep._step_inventory(_row(prep,root)) is False
        _assert_wait(prep,root,'project_policy_unavailable')
    finally:prep.close()
