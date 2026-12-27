from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_controls import PreprocessControlsMixin
from local_ai_hub.project_config import ProjectPathPolicy, ProjectSettings
from local_ai_hub.repo_tools import RepositoryTools


def test_actual_full_inventory_reuses_one_authoritative_main_batch_policy(tmp_path,monkeypatch):
    root=tmp_path/'repo';root.mkdir()
    for i in range(24):
        (root/f'file{i:02}.py').write_text(f'value={i}\n',encoding='utf-8')
    cfg={'server':{'state_dir':str(tmp_path/'state')},'preprocessing':{'enabled':False}}
    repo=RepositoryTools(cfg);rag=MagicMock();rag.workspace_id.return_value='workspace'
    prep=ProjectPreprocessor(cfg,services=MagicMock(),rag=rag,scheduler=MagicMock(),runtime=MagicMock(),repo_tools=repo)
    prep.enabled=True;prep.register(str(root));prep._yield=lambda:False
    seen=[];old=prep._project_path_allowed
    def tracked(root_value,path,settings,**kwargs):
        seen.append((path,settings,kwargs.get('path_policy')))
        return old(root_value,path,settings,**kwargs)
    monkeypatch.setattr(prep,'_project_path_allowed',tracked)
    try:
        with closing(prep._connect()) as con:
            row=dict(con.execute('SELECT * FROM projects WHERE root=?',(str(root),)).fetchone())
        assert prep._step_inventory(row)
        assert len(seen)==24
        policy=seen[0][2]
        assert isinstance(policy,ProjectPathPolicy) and policy.project_root==root
        assert all(candidate_policy is policy and settings is policy.settings for _,settings,candidate_policy in seen)
        with closing(prep._connect()) as con:
            assert con.execute('SELECT COUNT(*) FROM file_refs WHERE root=?',(str(root),)).fetchone()[0]==24
            assert con.execute('SELECT COUNT(*) FROM file_refs WHERE root=? AND needs_hash=1',(str(root),)).fetchone()[0]==24
            assert con.execute('SELECT phase FROM projects WHERE root=?',(str(root),)).fetchone()[0]=='hash'
    finally:prep.close()


def test_batch_policy_matches_standalone_exact_exclude_force_binary_and_missing(tmp_path):
    root=tmp_path/'repo';root.mkdir()
    paths=['src/ok.py','src/x.bin','src/custom.ext','excluded/no.py','soft/allow.py','soft/deny.py','override/allowed.py','override/denied.py','pre_only/no.py','.git/hidden.py','.local-ai.toml']
    for path in paths:
        target=root/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_text('',encoding='utf-8')
    settings=ProjectSettings(exclude_paths=('excluded/**',),force_include_paths=('soft/allow.py',),path_overrides={'override/allowed.py':'include','override/denied.py':'exclude'},preprocess_exclude_paths=('pre_only/**',),text_extensions=('.ext',),binary_extensions=('.bin',),max_file_size_bytes=10)
    repo=RepositoryTools({});repo.ignore_dirs.add('soft');repo.ignore_dirs.add('override')
    prep=SimpleNamespace(repo_tools=repo)
    cases=[(path,0) for path in paths]+[('src/missing.py',0),('src/ok.py',11),('../foreign.py',0)]
    def evaluate(policy):
        return [PreprocessControlsMixin._project_path_allowed(prep,str(root),path,settings,phase='preprocess',size_bytes=size,path_policy=policy) for path,size in cases]
    standalone=evaluate(None);batch=evaluate(ProjectPathPolicy(root,settings))
    assert batch==standalone==[True,False,True,False,True,False,True,False,False,False,False,False,False,False]


def test_batch_policy_remains_root_scoped_after_alias_drift_and_symlink_escape(tmp_path):
    own=tmp_path/'own';own.mkdir();other=tmp_path/'other';other.mkdir();(own/'ok.py').touch();(other/'ok.py').touch()
    alias=tmp_path/'alias'
    try:
        alias.symlink_to(own,target_is_directory=True)
        (own/'escape.py').symlink_to(other/'ok.py')
    except OSError as exc:
        if getattr(exc,'winerror',None)==1314:pytest.skip('Windows symlink fixture privilege unavailable')
        raise
    settings=ProjectSettings();policy=ProjectPathPolicy(alias,settings)
    # Real registry roots are canonical; own immutable scope still checks every candidate.
    assert policy.allows(own/'ok.py',phase='preprocess',size_bytes=0)
    assert not policy.allows(own/'escape.py',phase='preprocess',size_bytes=0)
    alias.unlink();alias.symlink_to(other,target_is_directory=True)
    assert not policy.allows(alias/'ok.py',phase='preprocess',size_bytes=0)
    assert policy.allows(own/'ok.py',phase='preprocess',size_bytes=0)
