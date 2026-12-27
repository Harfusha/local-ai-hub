import hashlib
from pathlib import Path
import shutil
import subprocess

import pytest
from local_ai_hub import process_utils, repo_tools_inventory, repo_tools_patch
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True,
                          env=process_utils.clean_git_env()).stdout


def write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


def init_repo(root, *, separate_git_dir=None):
    if shutil.which('git') is None:
        pytest.skip('Git unavailable')
    root.mkdir()
    args=['init','-q','-b','main']
    if separate_git_dir is not None:
        args.extend(['--separate-git-dir',str(separate_git_dir)])
    git(root,*args)
    git(root,'config','user.name','Synthetic fixture')
    git(root,'config','user.email','fixture@example.invalid')
    for name in ('pkg/deep/edited.py','pkg/deep/staged.py','pkg/deep/old.py','pkg/deep/clean.py','pkg/deep/late.py','app.py'):
        write(root,name,'initial\n')
    git(root,'add','.'); git(root,'commit','-qm','owned synthetic fixture')


def make_pre():
    pre=ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre.repo_tools=RepositoryTools({})
    return pre


def spy_git(monkeypatch):
    calls=[]
    real_run=repo_tools_patch.subprocess.run
    real_managed=process_utils.popen_managed
    real_inventory=repo_tools_inventory.popen_managed
    def run(argv, *args, **kwargs):
        calls.append(tuple(argv))
        return real_run(argv,*args,**kwargs)
    def managed(argv,*args,**kwargs):
        calls.append(tuple(argv))
        return real_managed(argv,*args,**kwargs)
    def inventory(argv,*args,**kwargs):
        calls.append(tuple(argv))
        return real_inventory(argv,*args,**kwargs)
    monkeypatch.setattr(repo_tools_patch.subprocess,'run',run)
    monkeypatch.setattr(process_utils,'popen_managed',managed)
    monkeypatch.setattr(repo_tools_inventory,'popen_managed',inventory)
    return calls


def dirty_repo(root):
    write(root,'pkg/deep/edited.py','modified\n')
    write(root,'pkg/deep/staged.py','stage me\n')
    git(root,'add','pkg/deep/staged.py')
    git(root,'mv','pkg/deep/old.py','pkg/deep/new.py')
    write(root,'pkg/deep/untracked.py','untracked\n')
    write(root,'pkg/deep/disallowed.py','not in current allowed inventory\n')
    return {p:'fixture-digest' for p in ('app.py','pkg/deep/clean.py','pkg/deep/edited.py','pkg/deep/late.py',
        'pkg/deep/new.py','pkg/deep/staged.py','pkg/deep/untracked.py')}


def test_actual_git_priority_and_single_read_only_call(tmp_path,monkeypatch):
    root=tmp_path/'repo'; init_repo(root); allowed=dirty_repo(root)
    pre=make_pre()
    # The published operator contract demonstrably calls these fields
    # changed_paths/staged_paths/untracked_paths, not modified/staged/untracked.
    public=pre.repo_tools.git_status(str(root))
    assert public['success'] and 'pkg/deep/edited.py' in public['changed_paths']
    assert 'pkg/deep/staged.py' in public['staged_paths']
    assert 'pkg/deep/untracked.py' in public['untracked_paths']
    calls=spy_git(monkeypatch)
    index=root/'.git'/'index'
    before=hashlib.sha256(index.read_bytes()).hexdigest()
    actual=pre._proactive_git_seeds(str(root),allowed)
    assert actual==['pkg/deep/edited.py','pkg/deep/new.py','pkg/deep/staged.py','pkg/deep/untracked.py','app.py']
    assert len(calls)==1 and '--no-optional-locks' in calls[0] and 'status' in calls[0]
    assert '--git-dir' in calls[0] and '--work-tree' in calls[0]
    assert hashlib.sha256(index.read_bytes()).hexdigest()==before
    assert not (root/'.git'/'index.lock').exists()
    # A new modified file changes the next priority observation; no status TTL.
    write(root,'pkg/deep/late.py','later modified\n')
    assert pre._proactive_git_seeds(str(root),allowed)[:2]==['pkg/deep/edited.py','pkg/deep/late.py']
    assert len(calls)==2


def test_non_git_and_nested_project_use_entrypoints_without_parent_probe(tmp_path,monkeypatch):
    root=tmp_path/'repo';init_repo(root)
    nested=root/'nested';nested.mkdir();write(nested,'app.py','local\n')
    write(root,'pkg/deep/edited.py','foreign parent modified\n')
    plain=tmp_path/'plain';plain.mkdir();write(plain,'app.py','local\n')
    calls=spy_git(monkeypatch);pre=make_pre()
    for project in (nested,plain):
        allowed={'app.py':'a','pkg/deep/edited.py':'b'}
        assert pre._proactive_git_seeds(str(project),allowed)==['app.py']
    assert calls==[]


def test_explicit_gitfile_and_foreign_environment_are_scoped(tmp_path,monkeypatch):
    actual=tmp_path/'repo'; foreign=tmp_path/'foreign'; metadata=tmp_path/'owned-metadata'
    init_repo(actual,separate_git_dir=metadata); init_repo(foreign)
    write(actual,'pkg/deep/edited.py','local modified\n')
    write(foreign,'pkg/deep/staged.py','foreign modified\n')
    monkeypatch.setenv('GIT_DIR',str(foreign/'.git'))
    monkeypatch.setenv('GIT_WORK_TREE',str(foreign))
    monkeypatch.setenv('GIT_INDEX_FILE',str(foreign/'.git'/'index'))
    pre=make_pre();calls=spy_git(monkeypatch)
    allowed={'pkg/deep/edited.py':'a','pkg/deep/staged.py':'b','app.py':'c'}
    assert pre._proactive_git_seeds(str(actual),allowed)==['pkg/deep/edited.py','app.py']
    assert len(calls)==1
    assert str(actual/'.git') in calls[0] and str(actual) in calls[0]


def test_symlink_git_marker_never_reads_foreign_status(tmp_path,monkeypatch):
    foreign=tmp_path/'foreign';init_repo(foreign)
    local=tmp_path/'local';local.mkdir();write(local,'app.py','local\n')
    try:
        (local/'.git').symlink_to(foreign/'.git',target_is_directory=True)
    except OSError as exc:
        if getattr(exc,'winerror',None)==1314:
            pytest.skip('Windows symlink privilege unavailable')
        raise
    calls=spy_git(monkeypatch);pre=make_pre()
    assert pre._proactive_git_seeds(str(local),{'app.py':'a'})==['app.py']
    assert calls==[]


def test_priority_cap_and_unavailable_fallback_no_extra_status(tmp_path,monkeypatch):
    pre=make_pre(); calls=[]
    statuses=[('??',f'pkg/deep/untracked{i:02}.py') for i in range(50)] + [(' M',f'pkg/deep/mod{i:02}.py') for i in range(40)]
    allowed={path:'a' for _,path in statuses};allowed['app.py']='a'
    def reader(root,*,pin_worktree):
        calls.append((root,pin_worktree))
        return statuses
    monkeypatch.setattr(pre.repo_tools,'_git_status_changes',reader)
    expected=[f'pkg/deep/mod{i:02}.py' for i in range(32)]
    assert pre._proactive_git_seeds(str(tmp_path),allowed)==expected
    assert calls==[(tmp_path,True)]
    monkeypatch.setattr(pre.repo_tools,'_git_status_changes',lambda *a,**k:None)
    monkeypatch.setattr(pre.repo_tools,'git_status',lambda *_:pytest.fail('must not launch broad Git status'))
    assert pre._proactive_git_seeds(str(tmp_path),allowed)==['app.py']


def test_existing_inventory_status_unpinned_contract_preserved(tmp_path,monkeypatch):
    root=tmp_path/'repo';init_repo(root);write(root,'pkg/deep/edited.py','modified\n')
    pre=make_pre();calls=spy_git(monkeypatch)
    result=pre.repo_tools._git_status_changes(root)
    assert (' M','pkg/deep/edited.py') in result
    assert len(calls)==1 and '--no-optional-locks' in calls[0]
    assert '--git-dir' not in calls[0] and '--work-tree' not in calls[0]


@pytest.mark.parametrize('agent_demand',[False,True])
def test_first_real_preprocessing_batch_prioritizes_current_git_or_agent_demand(tmp_path,monkeypatch,agent_demand):
    from contextlib import closing
    from unittest.mock import MagicMock

    root=tmp_path/'repo';init_repo(root);allowed=dirty_repo(root)
    cfg={'server':{'state_dir':str(tmp_path/'state')},'preprocessing':{'enabled':True,'code_index_files_per_step':1}}
    services=MagicMock()
    services.evidence_store.recent_paths.return_value=([{'path':'pkg/deep/clean.py','uses':1,'last_used':1}] if agent_demand else [])
    index=MagicMock();index.prune.return_value={'success':True}
    indexed={};batches=[]
    index.files_needing_reindex.side_effect=lambda _root,refs:[(p,d) for p,d in refs if indexed.get(p)!=d]
    def update(_root,refs):
        batches.append(tuple(refs));indexed.update(refs)
        return {'files_processed':len(refs),'cached':0}
    index.update_files_batch.side_effect=update
    prep=ProjectPreprocessor(cfg,services,MagicMock(),MagicMock(),MagicMock(),RepositoryTools(cfg),index)
    try:
        prep._init_db()
        prep._missing_refs_checked_generations.add((str(root),1,0))
        prep._project_path_allowed=lambda *_a,**_k:True
        prep._set_project=lambda *_a,**_k:None
        prep._record_progress=lambda *_a,**_k:None
        with closing(prep._connect()) as con,con:
            con.executemany('INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) VALUES(?,?,?,?,0,1,0.0)',
                [(str(root),p,d,32) for p,d in allowed.items()])
        calls=spy_git(monkeypatch)
        assert prep._step_code_index({'root':str(root),'generation':1})
        assert batches==[((('pkg/deep/clean.py' if agent_demand else 'pkg/deep/edited.py'),'fixture-digest'),)]
        assert sum('status' in call for call in calls)==(0 if agent_demand else 1)
    finally:
        prep.close()
