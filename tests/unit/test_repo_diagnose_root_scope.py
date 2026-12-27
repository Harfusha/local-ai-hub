from pathlib import Path
import pytest
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices


def _svc(monkeypatch):
    svc=LocalAIServices.__new__(LocalAIServices)
    svc.repo_tools=RepositoryTools({})
    calls=[];old=svc.repo_tools.file_slice
    def tracked(root,path,*args,**kwargs):
        calls.append(path);return old(root,path,*args,**kwargs)
    monkeypatch.setattr(svc.repo_tools,'file_slice',tracked)
    return svc,calls


def _trace(*paths):
    return 'Traceback (most recent call last):\n'+'\n'.join(f'  File "{p}", line {n}, in {fn}' for p,n,fn in paths)+'\nValueError: placeholder'


def _link(path,target):
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:
        if getattr(exc,'winerror',None)==1314:
            pytest.skip('Windows symlink fixture requires developer mode or privilege')
        raise


def test_outside_and_cwd_frames_never_take_project_cause(tmp_path,monkeypatch):
    root=tmp_path/'repo';root.mkdir();inside=root/'in.py';inside.write_text('internal = 1\n',encoding='utf-8')
    outside=tmp_path/'outside.py';outside.write_text('external = 2\n',encoding='utf-8')
    cwd=tmp_path/'cwd';cwd.mkdir();(cwd/'onlycwd.py').write_text('cwd_value = 3\n',encoding='utf-8');monkeypatch.chdir(cwd)
    svc,calls=_svc(monkeypatch)
    # Detect even unneeded unscoped existence probes; in-root file_slice may probe again.
    checked=[];old=Path.is_file
    def tracked(path):
        checked.append(path);return old(path)
    monkeypatch.setattr(Path,'is_file',tracked)
    result=svc.repo_diagnose(str(root),_trace((inside,1,'local'),(outside,1,'external'),('../outside.py',1,'traverse'),('onlycwd.py',1,'cwd')))
    assert result['success'] is True and result['frames_count']==4 and result['project_frames_count']==1
    assert [row['in_project'] for row in result['frames']]==[True,False,False,False]
    assert result['root_cause']['file']=='in.py' and 'internal = 1' in result['root_cause']['snippet']
    assert [row['file'] for row in result['frames'][1:]]==[outside.as_posix(),'../outside.py','onlycwd.py']
    assert all(not row['snippet'] for row in result['frames'][1:])
    assert calls==['in.py']
    assert all(path.is_absolute() and path.is_relative_to(root) for path in checked),checked


def test_symlink_escape_and_loop_never_report_project_frame(tmp_path,monkeypatch):
    root=tmp_path/'repo';root.mkdir();inside=root/'real.py';inside.write_text('inside_value = 1\n',encoding='utf-8')
    outside=tmp_path/'other.py';outside.write_text('outside_value = 2\n',encoding='utf-8')
    _link(root/'inside_alias.py',inside);_link(root/'escape.py',outside);_link(root/'loop.py',root/'loop.py')
    svc,calls=_svc(monkeypatch)
    result=svc.repo_diagnose(str(root),_trace(('inside_alias.py',1,'valid'),('escape.py',1,'escape'),('loop.py',1,'loop')))
    assert result['success'] is True and result['frames_count']==3 and result['project_frames_count']==1
    assert [row['file'] for row in result['frames']]==['real.py','escape.py','loop.py']
    assert [row['in_project'] for row in result['frames']]==[True,False,False]
    assert result['root_cause']['file']=='real.py' and 'inside_value = 1' in result['root_cause']['snippet']
    assert calls==['real.py'] and all(not row['snippet'] for row in result['frames'][1:])


def test_symlink_parent_segments_use_actual_canonical_path_not_lexical_approximation(tmp_path,monkeypatch):
    root=tmp_path/'repo';root.mkdir();local=root/'local.py';local.write_text('wrong_local = 1\n',encoding='utf-8')
    outside=tmp_path/'other';outside.mkdir();child=outside/'child';child.mkdir();(outside/'local.py').write_text('foreign = 2\n',encoding='utf-8')
    _link(root/'alias',child)
    svc,calls=_svc(monkeypatch)
    result=svc.repo_diagnose(str(root),_trace(('alias/../local.py',1,'trace')))
    assert result['frames_count']==1 and result['project_frames_count']==0
    assert result['root_cause']['file']=='alias/../local.py' and result['root_cause']['in_project'] is False
    assert not result['root_cause']['snippet'] and not calls


def test_malformed_nul_missing_and_root_relative_alias_preserve_valid_frames(tmp_path,monkeypatch):
    root=tmp_path/'repo';root.mkdir();(root/'nested').mkdir();inside=root/'in.py';inside.write_text('one = 1\ntwo = 2\n',encoding='utf-8')
    svc,calls=_svc(monkeypatch)
    result=svc.repo_diagnose(str(root),_trace(('bad\x00.py',1,'nul'),('missing.py',1,'missing'),('nested/../in.py',2,'valid'),(inside,2,'duplicate')))
    assert result['success'] is True and result['frames_count']==3 and result['project_frames_count']==1
    assert [row['file'] for row in result['frames']]==['bad\x00.py','missing.py','in.py']
    assert [row['in_project'] for row in result['frames']]==[False,False,True]
    assert result['root_cause']['line']==2 and 'two = 2' in result['root_cause']['snippet'] and calls==['in.py']


def test_external_only_frame_remains_trace_display_without_project_claim(tmp_path,monkeypatch):
    root=tmp_path/'repo';root.mkdir();outside=tmp_path/'other.py';outside.write_text('outside\n',encoding='utf-8')
    svc,calls=_svc(monkeypatch)
    result=svc.repo_diagnose(str(root),_trace((outside,1,'outer')))
    assert result['success'] is True and result['frames_count']==1 and result['project_frames_count']==0
    assert result['root_cause']==result['frames'][0] and result['root_cause']['in_project'] is False
    assert result['root_cause']['file']==outside.as_posix() and not result['root_cause']['snippet'] and not calls


def test_actual_http_repo_diagnose_scoped_external_frame(tmp_path,monkeypatch):
    import json
    import threading
    import urllib.request
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    root=tmp_path/'repo';root.mkdir();inside=root/'in.py';inside.write_text('local_value = 1\n',encoding='utf-8')
    outside=tmp_path/'outside.py';outside.write_text('external_secret_fixture = 2\n',encoding='utf-8')
    config=tmp_path/'config.toml';config.write_text(f'[local_ai_hub]\nconfig_schema_version=1\n[server]\nbind="127.0.0.1"\nport=11497\nstate_dir="{(tmp_path/"state").as_posix()}"\n[security]\nallowed_roots=["{root.as_posix()}"]\n[preprocessing]\nenabled=false\n[ollama]\nenabled=false\n',encoding='utf-8')
    app=LocalAIApp(str(config));previous=http_server.APP;http_server.APP=app
    monkeypatch.setattr(app.services,'_generate',lambda *args,**kwargs: pytest.fail('diagnose must not start a model'))
    server=http_server.LocalAIHTTPServer(('127.0.0.1',0),http_server.Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        req=urllib.request.Request(f'http://127.0.0.1:{server.server_address[1]}/api/repo/diagnose',data=json.dumps({'root':str(root),'text':_trace((inside,1,'local'),(outside,1,'external'))}).encode(),headers={'Content-Type':'application/json'},method='POST')
        with urllib.request.urlopen(req,timeout=5) as response:
            assert response.status==200
            body=json.load(response)
        assert body['success'] is True and body['project_frames_count']==1
        assert body['root_cause']['file']=='in.py' and 'local_value = 1' in body['root_cause']['snippet']
        assert body['frames'][1]['in_project'] is False and not body['frames'][1]['snippet']
        assert 'external_secret_fixture' not in repr(body)
    finally:
        server.shutdown();server.server_close();thread.join(timeout=2);http_server.APP=previous;app.close()
