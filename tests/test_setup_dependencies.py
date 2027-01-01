from __future__ import annotations

from email.message import Message
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from types import SimpleNamespace

import pytest


def _dist(version, deps=(), extras=()):
    msg = Message()
    for value in extras:
        msg['Provides-Extra'] = value
    return SimpleNamespace(version=version, requires=list(deps), metadata=msg)


def _lookup(entries):
    def lookup(name):
        if name not in entries:
            raise PackageNotFoundError(name)
        return entries[name]
    return lookup


def test_selected_requirements_verify_versions_transitive_extras_and_markers():
    from tools.setup_dependencies import installed_requirements_satisfied
    entries = {
        'base': _dist('2.1', ['base-child>=1', 'addon>=2; extra == "gpu"', 'not-here; python_version < "2"'], ['gpu']),
        'base-child': _dist('1.2'),
        'addon': _dist('2.3', ['base-child>=1']),
    }
    assert installed_requirements_satisfied(['base[gpu]>=2,<3'], lookup=_lookup(entries))
    assert installed_requirements_satisfied(['base>=2,<3'], lookup=_lookup(entries))
    assert not installed_requirements_satisfied(['base[unknown]>=2'], lookup=_lookup(entries))
    assert not installed_requirements_satisfied(['base[gpu]>=3'], lookup=_lookup(entries))
    del entries['addon']
    assert not installed_requirements_satisfied(['base[gpu]>=2'], lookup=_lookup(entries))
    assert installed_requirements_satisfied(['base>=2'], lookup=_lookup(entries))


def test_exact_manifest_comparison_excludes_unselected_isolated_dependency(tmp_path):
    from tools.setup_dependencies import unchanged_dependency_manifests
    old, new = tmp_path / 'old', tmp_path / 'new'
    old.mkdir(); new.mkdir()
    for path in (old, new):
        (path/'pyproject.toml').write_text('[project]\nname="hub"\nversion="1.0"\n', encoding='utf-8')
        (path/'requirements-core.txt').write_text('core>=1\n', encoding='utf-8')
        (path/'requirements-openvino.txt').write_text('openvino>=1\n', encoding='utf-8')
    (new/'requirements-laya-openvino.txt').write_text('openvino==2.0\n', encoding='utf-8')
    selected=('pyproject.toml','requirements-core.txt','requirements-openvino.txt')
    assert unchanged_dependency_manifests(old,new,selected)
    assert not unchanged_dependency_manifests(old,new,('requirements-laya-openvino.txt',))
    (new/'requirements-openvino.txt').write_text('openvino>=2\n',encoding='utf-8')
    assert not unchanged_dependency_manifests(old,new,selected)


def test_reuse_rejects_bad_requirements_and_missing_actual_distribution():
    from tools.setup_dependencies import installed_requirements_satisfied
    lookup=_lookup({'core':_dist('1.0')})
    assert not installed_requirements_satisfied(['missing>=1'],lookup=lookup)
    assert not installed_requirements_satisfied(['--index-url https://example.invalid'],lookup=lookup)
    assert not installed_requirements_satisfied(['core @ https://example.invalid/core.whl'],lookup=lookup)


def test_selected_main_requirements_ignore_unused_accelerator_and_isolated_laya(tmp_path):
    from tools import setup
    cfg={'features':{'rag':False,'reranker':False},'models':{},'_hardware':{'profile':'cpu'},'laya':{'enabled':True}}
    assert setup.selected_main_dependency_manifests(cfg,{'laya_runtime':True},token_economy=False)==('requirements-core.txt',)
    cfg={'features':{'rag':True,'reranker':True},'models':{'embedding_backend':'openvino','reranker_backend':'openvino'},'_hardware':{'profile':'integrated','npus':[{'vendor':'intel'}]},'laya':{'enabled':True}}
    assert setup.selected_main_dependency_manifests(cfg,{'laya_runtime':True},token_economy=False)==('requirements-core.txt','requirements-openvino.txt')
    chosen=setup.selected_main_dependency_manifests(cfg,{'laya_runtime':True,'ast_index':True},token_economy=True)
    assert chosen==('requirements-ast-index.txt','requirements-core.txt','requirements-openvino.txt','requirements-token-economy.txt')
    cfg['openvino']={'auto_install':False}
    assert setup.selected_main_dependency_manifests(cfg,{},token_economy=False)==('requirements-core.txt','requirements-local-nlp.txt')


def test_main_reuse_one_selected_environment_check_and_changed_requirements_rebuild(tmp_path, monkeypatch):
    from tools import setup
    old,new=tmp_path/'installed',tmp_path/'incoming';old.mkdir();new.mkdir()
    for path in (old,new):
        (path/'pyproject.toml').write_text('[project]\nname="local-ai-hub"\nversion="8.2.1"\n',encoding='utf-8')
        (path/'requirements-core.txt').write_text('core>=1\n',encoding='utf-8')
        (path/'requirements-openvino.txt').write_text('openvino>=1\n',encoding='utf-8')
    (new/'requirements-laya-openvino.txt').write_text('openvino==2.0\n',encoding='utf-8')
    cfg={'features':{'rag':True,'reranker':True},'models':{'embedding_backend':'openvino','reranker_backend':'openvino'},'_hardware':{'profile':'integrated'},'laya':{'enabled':True}}
    seen=[]
    monkeypatch.setattr(setup,'verify_selected_environment_groups',lambda python,environment,groups,**kw: seen.append((environment,tuple(groups),kw)) or frozenset(groups))
    plan=setup.verified_main_dependency_reuse(old,new,cfg,{'laya_runtime':True},token_economy=False)
    assert plan==frozenset(('requirements-core.txt','requirements-openvino.txt'))
    assert len(seen)==1 and seen[0][0]==old/'.venv' and seen[0][2]['absent_packages']==('laya','vegaml')
    (new/'requirements-openvino.txt').write_text('openvino>=3\n',encoding='utf-8')
    assert setup.verified_main_dependency_reuse(old,new,cfg,{},token_economy=False) is None
    assert len(seen)==1


def test_new_laya_npu_manifest_only_base_reuse_and_missing_healthy_check_falls_back(tmp_path, monkeypatch):
    from tools import setup
    old,new=tmp_path/'installed',tmp_path/'incoming';old.mkdir();new.mkdir()
    for path in (old,new):(path/'requirements-laya-runtime.txt').write_text('laya==0.4.31\n',encoding='utf-8')
    (new/'requirements-laya-openvino.txt').write_text('openvino==2026.3.1\n',encoding='utf-8')
    monkeypatch.setattr(setup,'_laya_xpu_wheel_supported',lambda _cfg:True)
    monkeypatch.setattr(setup,'needs_laya_openvino_for_setup',lambda _cfg:True)
    seen=[]
    monkeypatch.setattr(setup,'verify_selected_environment',lambda python,env,manifests,**kw:seen.append((env,tuple(p.name for p in manifests),kw['extra_requirements'])) or True)
    plan=setup.verified_laya_dependency_reuse(old,new,{'hardware':{'profile':'integrated'}},allow_cpu=True)
    assert plan==frozenset(('requirements-laya-runtime.txt',))
    assert seen==[(old/'tool-envs/laya',('requirements-laya-runtime.txt',),('torch==2.14.0+xpu','pip'))]
    monkeypatch.setattr(setup,'verify_selected_environment',lambda *_a,**_kw:False)
    assert setup.verified_laya_dependency_reuse(old,new,{'hardware':{'profile':'integrated'}},allow_cpu=True)==frozenset()


def test_same_root_update_requires_last_successful_manifest_receipt(tmp_path):
    import hashlib
    import json
    from tools.setup_dependencies import unchanged_dependency_manifests, dependency_manifest_digests
    p=tmp_path/'requirements-core.txt';p.write_text('core>=1\n',encoding='utf-8')
    assert not unchanged_dependency_manifests(tmp_path,tmp_path,(p.name,))
    expected={p.name:hashlib.sha256(p.read_bytes()).hexdigest()}
    assert dependency_manifest_digests(tmp_path,(p.name,))==expected
    (tmp_path/'setup-report.json').write_text(json.dumps({'status':'completed','source_revision':'a'*40,'dependency_manifest_digests':expected}),encoding='utf-8')
    assert unchanged_dependency_manifests(tmp_path,tmp_path,(p.name,))
    p.write_text('core>=2\n',encoding='utf-8')
    assert not unchanged_dependency_manifests(tmp_path,tmp_path,(p.name,))


def test_verified_interpreter_repairs_only_requested_manifest_without_pip_wheel_upgrade(tmp_path, monkeypatch):
    from tools import setup
    python=tmp_path/'python.exe';req=tmp_path/'requirements-laya-openvino.txt';req.write_text('openvino==2026.3.1\n',encoding='utf-8')
    calls=[]
    monkeypatch.setattr(setup,'run',lambda cmd,**_kw:calls.append(cmd))
    assert setup.install_requirements(python,req,optional=True,upgrade_tools=False)
    assert calls==[[str(python),'-m','pip','install','--disable-pip-version-check','-r',str(req)]]


def test_group_probe_reports_installed_and_stale_requirements_separately(tmp_path, monkeypatch):
    import json
    import sys
    from tools import setup_dependencies as dependencies
    good = tmp_path / 'requirements-core.txt'
    stale = tmp_path / 'requirements-openvino.txt'
    good.write_text('packaging>=1\n', encoding='utf-8')
    stale.write_text('local-ai-hub-synthetic-absent-fixture>=1\n', encoding='utf-8')
    groups = {good.name: (good,), stale.name: (stale,)}
    calls = []
    def probe(command, **kwargs):
        # Execute real grouped metadata and identity verification, without
        # depending on pytest's host/user-site packages being visible to -I.
        calls.append(command)
        verified = dependencies._probe(json.loads(kwargs['input']))
        return SimpleNamespace(returncode=0 if verified is not None else 1, stdout=json.dumps({'verified_groups': verified}))
    monkeypatch.setattr(dependencies.subprocess, 'run', probe)
    assert dependencies.verify_selected_environment_groups(Path(sys.executable), Path(sys.prefix), groups) == frozenset((good.name,))
    assert len(calls) == 1 and calls[0][1:3] == ['-I', '-B']
    assert dependencies.verify_selected_environment_groups(Path(sys.executable), tmp_path, groups) is None


def test_main_dependency_plan_preserves_healthy_core_for_stale_optional(tmp_path, monkeypatch):
    from tools import setup
    old, new = tmp_path / 'installed', tmp_path / 'incoming'
    old.mkdir(); new.mkdir()
    manifests = ('requirements-core.txt', 'requirements-openvino.txt')
    for path in (old, new):
        (path / 'pyproject.toml').write_text('[project]\nname="local-ai-hub"\nversion="8.2.1"\n', encoding='utf-8')
        for name in manifests:
            (path / name).write_text('packaging>=1\n', encoding='utf-8')
    cfg = {'features': {'rag': True, 'reranker': True}, 'models': {'embedding_backend': 'openvino', 'reranker_backend': 'openvino'}, '_hardware': {'profile': 'integrated'}, 'laya': {'enabled': True}}
    calls = []
    monkeypatch.setattr(setup, 'verify_selected_environment', lambda *_a, **_kw: False)
    def probe(_python, env, groups, **kw):
        calls.append((env, groups, kw))
        return frozenset((manifests[0],))
    monkeypatch.setattr(setup, 'verify_selected_environment_groups', probe, raising=False)
    plan = setup.verified_main_dependency_reuse(old, new, cfg, {'laya_runtime': True}, token_economy=False)
    assert plan == frozenset((manifests[0],))
    assert len(calls) == 1 and calls[0][0] == old/'.venv'
    assert set(calls[0][1]) == set(manifests)
    assert calls[0][2]['absent_packages'] == ('laya', 'vegaml')


def test_unchanged_isolated_laya_never_calls_resolver_or_device_probe(tmp_path, monkeypatch):
    from tools import setup
    monkeypatch.setattr(setup, 'needs_laya_openvino_for_setup', lambda _cfg: True)
    monkeypatch.setattr(setup, 'install_laya_requirements', lambda *_a, **_kw: pytest.fail('must not reinstall healthy Laya'))
    monkeypatch.setattr(setup, 'install_requirements', lambda *_a, **_kw: pytest.fail('must not reinstall healthy OpenVINO'))
    monkeypatch.setattr(setup, 'run', lambda *_a, **_kw: pytest.fail('must not create another environment'))
    python = setup.venv_python(tmp_path/'tool-envs'/'laya')
    python.parent.mkdir(parents=True)
    python.write_text('existing isolated interpreter', encoding='utf-8')
    assert setup.prepare_isolated_laya_runtime(tmp_path, {}, allow_cpu=True, reused=frozenset(('requirements-laya-runtime.txt', 'requirements-laya-openvino.txt'))) == (True, None)


def test_unchanged_isolated_laya_verifies_both_selected_manifests_once(tmp_path, monkeypatch):
    from tools import setup
    old, new = tmp_path/'old', tmp_path/'new'
    old.mkdir(); new.mkdir()
    names = ('requirements-laya-runtime.txt', 'requirements-laya-openvino.txt')
    for path in (old,new):
        for name in names:
            (path/name).write_text('packaging>=1\n',encoding='utf-8')
    monkeypatch.setattr(setup, '_laya_xpu_wheel_supported', lambda _cfg: True)
    monkeypatch.setattr(setup, 'needs_laya_openvino_for_setup', lambda _cfg: True)
    calls=[]
    monkeypatch.setattr(setup,'verify_selected_environment', lambda _python,env,manifests,**kw: calls.append((env,tuple(p.name for p in manifests),kw['extra_requirements'])) or True)
    assert setup.verified_laya_dependency_reuse(old,new,{},allow_cpu=True) == frozenset(names)
    assert calls == [(old/'tool-envs'/'laya',names,('torch==2.14.0+xpu','pip'))]


def test_new_laya_npu_dependency_enters_only_its_own_resolver(tmp_path, monkeypatch):
    from tools import setup
    python=setup.venv_python(tmp_path/'tool-envs'/'laya')
    python.parent.mkdir(parents=True)
    python.write_text('existing isolated interpreter',encoding='utf-8')
    monkeypatch.setattr(setup,'needs_laya_openvino_for_setup',lambda _cfg:True)
    monkeypatch.setattr(setup,'install_laya_requirements',lambda *_a,**_kw:pytest.fail('must not reinstall healthy Laya base'))
    calls=[]
    monkeypatch.setattr(setup,'run',lambda cmd,**_kw:calls.append(cmd))
    assert setup.prepare_isolated_laya_runtime(tmp_path,{},allow_cpu=True,reused=frozenset(('requirements-laya-runtime.txt',)))==(True,None)
    assert calls==[[str(python),'-m','pip','install','--disable-pip-version-check','-r',str(tmp_path/'requirements-laya-openvino.txt')]]


def test_installer_does_not_dispatch_retired_neural_decision_provisioning():
    import ast
    from pathlib import Path
    from tools import setup

    tree = ast.parse(Path(setup.__file__).read_text(encoding="utf-8"))
    forbidden = {"prepare_isolated_laya_runtime", "verified_laya_dependency_reuse", "download_trained_model"}
    calls = {node.func.id for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert not calls & forbidden
