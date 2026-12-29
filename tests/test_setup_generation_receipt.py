from __future__ import annotations

import ast
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

from local_ai_hub import generated_assets as assets
from local_ai_hub import generator
from local_ai_hub import setup_generation_receipt as receipt
from local_ai_hub.runtime_source_identity import package_source_fingerprint
from tools.setup_report import write_setup_report
from test_generation_provider_preflight import CFG, INSTALL_ID, fixture_install

REVISION="a"*40
SETUP_SOURCE=Path(__file__).resolve().parents[1]/"tools/setup.py"


def setup_fixture(tmp_path):
    source=tmp_path/"source"
    install=tmp_path/"install"
    generation=fixture_install(install)
    for root in (source,install):
        package=root/"src/local_ai_hub";package.mkdir(parents=True)
        (package/"__init__.py").write_bytes(b"fixture = True\n")
    verified=receipt.capture_verified_setup_generation_source(source,install,REVISION)
    assert verified is not None
    return source,install,verified,generation


def emit(install,verified,generation,*,successful=True,report=None):
    value=receipt.build_setup_generation_receipt(
        install,source=verified,actual_generation_id=generation,setup_generation_succeeded=successful)
    report=report or {"schema_version":1,"status":"completed","source_revision":REVISION,
                      "install_dir":str(install)}
    report["agent_generation"]=value
    write_setup_report(install,report)
    return value


def read(install,verified):
    return receipt.read_prior_setup_generation_receipt(
        install,expected_install_id=INSTALL_ID,expected_runtime_source_sha256=verified.runtime_source_sha256)


def snapshot(root):
    return {p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob("*")
            if p.is_file() and not p.is_symlink()}


def test_actual_publisher_return_and_existing_atomic_report_are_bound(tmp_path):
    _,install,verified,generation=setup_fixture(tmp_path)
    # Exact canonical publisher result; its generation ID is not obtained
    # from reading the mutable manifest in the setup receipt builder.
    result=generator.write_all_generated(CFG,install)
    returned=receipt.actual_setup_generation_id(result)
    assert returned==generation
    before=snapshot(install)
    value=receipt.build_setup_generation_receipt(
        install,source=verified,actual_generation_id=returned,setup_generation_succeeded=True)
    assert value["status"]=="owned_setup_generation_verified"
    assert value["generation_id"]==generation and value["install_id"]==INSTALL_ID
    assert value["source_revision"]==REVISION and value["runtime_source_sha256"]==package_source_fingerprint(install/"src/local_ai_hub")
    assert snapshot(install)==before
    assert emit(install,verified,returned)==value
    assert read(install,verified)==value


@pytest.mark.parametrize("result",[
    None,{},{"generation":["a"*64]},{"generation":["a"*64],"activation":["already_active"]},
    {"generation":["bad"],"activation":["published_pending_provider_reload"]},
    {"generation":["a"*64,"a"*64],"activation":["published_pending_provider_reload"]},
    {"generation":["a"*64],"activation":["published_pending_provider_reload"],"recovery":["old"]},
])
def test_no_source_self_adoption_without_actual_return(result):
    assert receipt.actual_setup_generation_id(result) is None


@pytest.mark.parametrize("case",["missing_actual_id","wrong_actual_id","failed_setup","malformed_success",
                                    "unverified_source","source_changed","owner_changed"])
def test_failed_or_unverified_setup_cannot_claim_current_self_asserted_generation(tmp_path,case):
    _,install,verified,generation=setup_fixture(tmp_path)
    actual=generation;successful=True
    if case=="missing_actual_id":
        actual=None
    elif case=="wrong_actual_id":
        actual="b"*64
    elif case=="failed_setup":
        successful=False
    elif case=="malformed_success":
        successful="true"
    elif case=="unverified_source":
        verified=None
    elif case=="source_changed":
        (install/"src/local_ai_hub/__init__.py").write_bytes(b"other source")
    elif case=="owner_changed":
        marker=install/".local-ai-hub-install-ownership.json"
        marker.unlink()
    before=snapshot(install)
    value=receipt.build_setup_generation_receipt(
        install,source=verified,actual_generation_id=actual,setup_generation_succeeded=successful)
    assert value["status"]=="unavailable" and "generation_id" not in value
    if case in {"failed_setup","malformed_success"}:
        assert value["reason"]=="setup_generation_not_confirmed"
    assert snapshot(install)==before


@pytest.mark.parametrize("case",["missing","old","failed","malformed","duplicate","unhashable_status",
                                    "wrong_revision","wrong_root","wrong_owner","wrong_source","wrong_capability"])
def test_report_without_exact_successful_owner_binding_never_adopted(tmp_path,case):
    _,install,verified,generation=setup_fixture(tmp_path)
    if case!="missing":
        value=emit(install,verified,generation)
        path=install/"setup-report.json"
        report=json.loads(path.read_bytes())
        if case=="old":
            report.pop("agent_generation")
        elif case=="failed":
            report["status"]="failed"
        elif case=="unhashable_status":
            report["status"]={}
        elif case=="wrong_revision":
            report["source_revision"]="c"*40
        elif case=="wrong_root":
            report["install_dir"]=str(tmp_path/"other")
        elif case=="wrong_owner":
            report["agent_generation"]["install_id"]="other"
        elif case=="wrong_source":
            report["agent_generation"]["runtime_source_sha256"]="b"*64
        elif case=="wrong_capability":
            report["agent_generation"]["capability_generation"]="b"*64
        raw=json.dumps(report).encode()
        if case=="malformed":
            raw=b"{"
        elif case=="duplicate":
            raw=raw[:-1]+b',"status":"completed"}'
        path.write_bytes(raw)
    before=snapshot(install)
    with pytest.raises(assets.GenerationRefreshError):
        read(install,verified)
    assert snapshot(install)==before


def test_prior_setup_report_retained_during_change_and_exact_rollback(tmp_path):
    _,install,verified,generation=setup_fixture(tmp_path)
    old=emit(install,verified,generation)
    report_bytes=(install/"setup-report.json").read_bytes()
    newer=generator.write_all_generated({**CFG,"_execution_manifest":{"generation_id":"b"*64,"tasks":{}}},install)["generation"][0]
    assert newer!=generation
    # A prior report is retained but its recorded generation is not current.
    with pytest.raises(assets.GenerationRefreshError,match="generation_changed"):
        read(install,verified)
    assert (install/"setup-report.json").read_bytes()==report_bytes
    restored=generator.write_all_generated(CFG,install)["generation"][0]
    assert restored==generation
    assert read(install,verified)==old


def test_report_write_failure_preserves_previous_exact_receipt_without_new_claim(tmp_path,monkeypatch):
    from tools import setup_report
    _,install,verified,generation=setup_fixture(tmp_path)
    old=emit(install,verified,generation)
    report_bytes=(install/"setup-report.json").read_bytes()
    newer=generator.write_all_generated({**CFG,"_execution_manifest":{"generation_id":"b"*64,"tasks":{}}},install)["generation"][0]
    new=receipt.build_setup_generation_receipt(install,source=verified,actual_generation_id=newer,
                                               setup_generation_succeeded=True)
    assert new["status"]=="owned_setup_generation_verified"
    def fail(*_args):
        raise OSError("synthetic report publish failure")
    monkeypatch.setattr(setup_report.os,"replace",fail)
    with pytest.raises(OSError,match="synthetic report"):
        write_setup_report(install,{"schema_version":1,"status":"completed","source_revision":REVISION,
                                    "install_dir":str(install),"agent_generation":new})
    assert (install/"setup-report.json").read_bytes()==report_bytes
    with pytest.raises(assets.GenerationRefreshError,match="generation_changed"):
        read(install,verified)


@pytest.mark.parametrize("case",["changed_source","changed_owner","changed_static","linked_report","oversize_report"])
def test_readback_requires_active_owner_source_and_current_provider_closure(tmp_path,case):
    _,install,verified,generation=setup_fixture(tmp_path)
    emit(install,verified,generation)
    if case=="changed_source":
        (install/"src/local_ai_hub/__init__.py").write_bytes(b"different runtime")
    elif case=="changed_owner":
        marker=install/".local-ai-hub-install-ownership.json"
        value=json.loads(marker.read_bytes());value["install_id"]="other";marker.write_text(json.dumps(value))
    elif case=="changed_static":
        (install/"plugins/codex/local-ai-hub/hooks/codex_hook.py").write_bytes(b"human edit")
    elif case=="oversize_report":
        (install/"setup-report.json").write_bytes(b"x"*(receipt._SETUP_REPORT_LIMIT+1))
    else:
        path=install/"setup-report.json";other=tmp_path/"other-report"
        path.rename(other)
        try:
            path.symlink_to(other)
        except OSError:
            pytest.skip("symlink unavailable")
    with pytest.raises(assets.GenerationRefreshError):
        read(install,verified)


def test_dirty_unpinned_or_generate_only_source_capture_not_authorized(tmp_path):
    source,install,verified,_=setup_fixture(tmp_path)
    assert receipt.capture_verified_setup_generation_source(source,install,"not-verified") is None
    # Exercise exact source verification branch without bootstrapping unrelated
    # installer runtime, external clients, or a real Git checkout.
    main=next(n for n in ast.parse(SETUP_SOURCE.read_text()).body
              if isinstance(n,ast.FunctionDef) and n.name=="main")
    index=next(i for i,n in enumerate(main.body) if isinstance(n,ast.Assign)
               and any(isinstance(t,ast.Attribute) and t.attr=="_generation_source_verification" for t in n.targets))
    nodes=main.body[index:index+2]
    assert isinstance(nodes[1],ast.If)
    code=compile(ast.fix_missing_locations(ast.Module(body=nodes,type_ignores=[])),str(SETUP_SOURCE),"exec")
    for generate_only,expected,dirty,allowed in [(False,REVISION,False,True),(False,REVISION,True,False),
                                                 (True,REVISION,False,False),(False,None,False,False)]:
        args=SimpleNamespace(generate_only=generate_only,expected_revision=expected,allow_dirty_source=dirty,config=None)
        def verify_source(*_args,**kwargs):
            sink=kwargs.get("generation_source_receipts")
            if sink is not None:
                sink.append(receipt.capture_verified_setup_generation_source(source,install,REVISION))
            return REVISION
        env={"args":args,"select_config_source":lambda _:(None,{},install),
             "verify_source_revision":verify_source,"UPDATE_SOURCE_ROOT":source,
             "parser":SimpleNamespace(error=lambda message:pytest.fail(message)),"log":lambda *a:None}
        exec(code,env)
        assert isinstance(args._generation_source_verification,receipt.VerifiedSetupGenerationSource)==allowed


def _compiled_setup_function(name,*,end_marker=None):
    tree=ast.parse(SETUP_SOURCE.read_text())
    function=copy.deepcopy(next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==name))
    if end_marker is not None:
        i=next(i for i,n in enumerate(function.body) if end_marker(n))
        function.body=function.body[:i+1]
    module=ast.Module(body=[ast.ImportFrom(module="__future__",names=[ast.alias(name="annotations")],level=0),function],type_ignores=[])
    return compile(ast.fix_missing_locations(module),str(SETUP_SOURCE),"exec")


@pytest.mark.parametrize("drift", ["none","after_capture","after_physical_diff","dirty_opt_in"])
def test_source_receipt_is_retained_only_inside_existing_actual_git_verification_fence(tmp_path,monkeypatch,drift):
    import fnmatch
    import os
    import re
    import shutil
    import subprocess
    import tempfile
    from tools import update_transaction

    git=shutil.which("git")
    if git is None:
        pytest.skip("Git unavailable")
    source=tmp_path/"synthetic-repository";source.mkdir()
    target=tmp_path/"installation"
    package=source/"src/local_ai_hub";package.mkdir(parents=True)
    file=package/"__init__.py";file.write_text("fixture=True\n")
    def git_run(*args):
        return subprocess.run([git,"-C",str(source),*args],check=True,capture_output=True,text=True)
    git_run("init","-q")
    git_run("add","src/local_ai_hub/__init__.py")
    git_run("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm","fixture")
    revision=git_run("rev-parse","HEAD").stdout.strip()
    events=[]
    original_capture=receipt.capture_verified_setup_generation_source
    def capture(*args,**kwargs):
        events.append("capture")
        result=original_capture(*args,**kwargs)
        if drift=="after_capture":
            file.write_text("fixture=False\n")
        return result
    monkeypatch.setattr(receipt,"capture_verified_setup_generation_source",capture)
    def run(command,*,check,timeout,capture,env=None):
        call=list(command)
        # Exact source invokes Git; point to this synthetic repo only.
        assert call[0]=="git" and call[1:3]==["-C",str(source)]
        events.append("git")
        result=subprocess.run([git,*call[1:]],check=check,timeout=timeout,
                              capture_output=capture,text=True,env=env)
        if drift=="after_physical_diff" and "diff" in call and result.returncode==0:
            file.write_text("fixture=False\n")
        return result
    env={"SOURCE_ROOT":source,"Path":Path,"Any":object,"run":run,"os":os,"re":re,
         "tempfile":tempfile,"fnmatch":fnmatch,"_update_transaction_module":update_transaction}
    exec(_compiled_setup_function("verify_source_revision"),env)
    verify_source=env["verify_source_revision"]
    # Existing verification without capture performs the same original Git
    # calls and never invokes the new source fingerprint path.
    if drift=="none":
        assert verify_source(revision,install_root=target)==revision
        baseline_git_calls=events.count("git")
        assert "capture" not in events
        events.clear()
    if drift=="dirty_opt_in":
        file.write_text("fixture=False\n")
    sink=[]
    if drift in {"after_capture","after_physical_diff"}:
        with pytest.raises(RuntimeError,match="source checkout"):
            verify_source(revision,install_root=target,generation_source_receipts=sink)
        assert not sink and events.count("capture")==1
    else:
        assert verify_source(revision,install_root=target,allow_dirty_source=drift=="dirty_opt_in",
                             generation_source_receipts=sink)==revision
        if drift=="dirty_opt_in":
            assert not sink and "capture" not in events
        else:
            assert len(sink)==1 and events.count("capture")==1
            assert sink[0].source_revision==revision
            assert sink[0].runtime_source_sha256==package_source_fingerprint(package)
            assert events.count("git")==baseline_git_calls
            assert events.index("capture")==2  # initial HEAD/status, then existing physical/final fences


def test_actual_setup_writer_and_selected_provider_prefix_thread_returned_id(tmp_path):
    source,install,verified,generation=setup_fixture(tmp_path)
    actual_result=generator.write_all_generated(CFG,install)
    env={"SOURCE_ROOT":source,"sync_packaged_defaults":lambda *_:None,
         "_write_current_generated":lambda *a,**k:actual_result,
         "_verified_portable_source_root":lambda:None,"log":lambda *_:None,
         "sync_generated_prompt_policies":lambda *_:None}
    exec(_compiled_setup_function("write_generated_agent_manifests"),env)
    actual_writer=env["write_generated_agent_manifests"]
    assert actual_writer(install,Path("synthetic-python"),None,CFG)==generation
    env["_write_current_generated"]=lambda *a,**k:None
    assert actual_writer(install,Path("synthetic-python"),None,CFG) is None
    # Exact actual configure_agents prefix ends at the receipt append, before
    # any external provider configuration/activation.
    def receipt_append(node):
        return isinstance(node,ast.If) and "generation_setup_ids.append" in ast.unparse(node)
    e={"build_codex_mcp_entries":lambda *a,**k:{},"agent_path_overrides":lambda cfg:{},
       "_canonical_previous_codex_transport":lambda v:None,
       "write_generated_agent_manifests":lambda *a,**k:generation,
       "_agent_component_enabled":lambda *a,**k:False}
    exec(_compiled_setup_function("_configure_agents_impl",end_marker=receipt_append),e)
    # Exercise the actual public wrapper too; it must carry the sink into
    # the implementation while preserving the previous install-root owner.
    e.update({"Path":Path,"_ACTIVE_INSTALL_ROOT":None,"write_install_manifest":lambda *_:None})
    exec(_compiled_setup_function("configure_agents"),e)
    ids=[]
    e["configure_agents"](install,Path("synthetic-python"),None,{"agents":{"codex":False}},
                          generation_setup_ids=ids)
    assert ids==[generation] and e["_ACTIVE_INSTALL_ROOT"] is None


@pytest.mark.parametrize(("selected","fail","verified_source","runtime_cleaned"),
                         [(True,False,True,True),(False,False,True,True),
                          (True,True,True,True),(True,False,False,True),(True,False,True,False)])
def test_actual_full_setup_branch_and_report_handoff(tmp_path,selected,fail,verified_source,runtime_cleaned):
    source,install,verified,generation=setup_fixture(tmp_path)
    tree=ast.parse(SETUP_SOURCE.read_text())
    run=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="install_managed_runtime")
    start=next(i for i,n in enumerate(run.body) if isinstance(n,ast.AnnAssign)
               and isinstance(n.target,ast.Name) and n.target.id=="agent_config_error")
    stop=next(i for i,n in enumerate(run.body[start:],start) if isinstance(n,ast.Try))
    report_index=next(i for i,n in enumerate(run.body) if isinstance(n,ast.Assign)
                      and any(isinstance(t,ast.Subscript) and isinstance(t.value,ast.Name)
                              and t.value.id=="install_report" and isinstance(t.slice,ast.Constant)
                              and t.slice.value=="agent_generation" for t in n.targets))
    def configure(*_a,**kwargs):
        if "generation_setup_ids" in kwargs:
            kwargs["generation_setup_ids"].append(generation)
        if fail:
            raise OSError("fixture activation failure")
        return []
    args=SimpleNamespace(skip_agent_config=not selected,non_interactive=True,
                         _generation_source_verification=verified if verified_source else None)
    env={"args":args,"setup_cfg":{},"install_dir":install,"hub_python":Path("synthetic-python"),"serena":None,
         "cfg":CFG,"include_companion":False,"setup_choices":{},"sys":sys,
         "configure_agents":configure,"write_generated_agent_manifests":lambda *a,**k:generation,
         "prior_codex_transport":None,"_canonical_previous_codex_transport":lambda v:None,
         "log":lambda *_:None,"runtime_cleaned":runtime_cleaned,
         "install_report":{"source_revision":REVISION}}
    block=ast.Module(body=run.body[start:stop+1]+run.body[report_index-1:report_index+1],type_ignores=[])
    exec(compile(ast.fix_missing_locations(block),str(SETUP_SOURCE),"exec"),env)
    value=env["install_report"]["agent_generation"]
    assert (value["status"]=="owned_setup_generation_verified")== (not fail and verified_source and runtime_cleaned)
    if fail or not verified_source or not runtime_cleaned:
        assert "generation_id" not in value
    # The receipt is attached only after final owner publication, immediately
    # before the existing report writer, not during generation-only setup.
    owner=next(n for n in ast.walk(run) if isinstance(n,ast.Call)
               and isinstance(n.func,ast.Name) and n.func.id=="write_install_manifest"
               and n.lineno>run.body[start].lineno)
    writer=next(n for n in ast.walk(run) if isinstance(n,ast.Call)
                and isinstance(n.func,ast.Name) and n.func.id=="write_setup_report"
                and n.lineno>run.body[report_index].lineno)
    committed=next(n for n in ast.walk(run) if isinstance(n,ast.Call)
                   and isinstance(n.func,ast.Attribute) and n.func.attr=="commit"
                   and isinstance(n.func.value,ast.Name) and n.func.value.id=="runtime_transaction")
    assert committed.lineno<run.body[start].lineno<owner.lineno<run.body[report_index].lineno<writer.lineno
