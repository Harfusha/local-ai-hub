from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from local_ai_hub import generated_assets as assets
from local_ai_hub import generator
from local_ai_hub import generation_provider_preflight as closure
from local_ai_hub.install_identity import INSTALL_MANIFEST_NAME
from local_ai_hub.json_utils import dumps as json_dumps

INSTALL_ID = "fixture-installed-owner"
CAPABILITY = "a"*64
CFG = {"hardware":{"profile":"cpu"},"_execution_manifest":{"generation_id":CAPABILITY,"tasks":{}}}


def fixture_install(root, providers=("codex",)):
    root.mkdir(exist_ok=True)
    (root/INSTALL_MANIFEST_NAME).write_text(json.dumps({
        "schema_version":1,"product":"local-ai-hub","install_id":INSTALL_ID,
        "install_root":str(root.resolve()),"managed_paths":["generated","skills","plugins"],
    }))
    (root/"pyproject.toml").write_text('[project]\nname="fixture"\nversion="1"\n')
    for provider in providers:
        for name in generator._PROVIDER_RUNTIME_ASSETS[provider]:
            path=root/f"plugins/{provider}/local-ai-hub/{name}"
            path.parent.mkdir(parents=True,exist_ok=True)
            data=b'{"synthetic":true}' if path.suffix==".json" else b"# synthetic fixture\n"
            path.write_bytes(data)
    # Actual canonical installed-profile renderer, no model/provider/host.
    return generator.write_all_generated(CFG,root)["generation"][0]


def verify(root,generation):
    return closure.preflight_installed_provider_generation(root,expected_install_id=INSTALL_ID,
                                                          expected_generation_id=generation)


def marker_path(provider="codex"):
    return f"plugins/{provider}/local-ai-hub/capability-generation.json"


def runtime_path(provider,name):
    return f"plugins/{provider}/local-ai-hub/{name}"


def snapshot(root):
    return {p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob("*")
            if p.is_file() and not p.is_symlink()}


def refusal(code):
    return pytest.raises(assets.GenerationRefreshError,match=f"^{code}$")


def marker_bytes(marker,*,recompute=True):
    if recompute:
        basis={key:marker[key] for key in ("schema_version","capability_generation","generator_contract","files")}
        marker["content_id"]=hashlib.sha256(json_dumps(basis,sort_keys=True).encode()).hexdigest()
    return json_dumps(marker).encode()+b"\n"


def rebind_global(root,changed,*,retired=(),capability=None):
    """Synthetic self-consistent global receipt to isolate nested marker proof."""
    manifest=assets.read_generation(root)
    for name,content in changed.items():
        path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(content)
        manifest["files"][name]=hashlib.sha256(content).hexdigest()
    for name in retired:
        manifest["files"].pop(name)
    if capability is not None:
        manifest["capability_generation"]=capability
    basis={key:manifest[key] for key in ("generator_contract","capability_generation","files")}
    manifest["generation_id"]=hashlib.sha256(assets._encoded(basis)).hexdigest()
    (root/assets.GENERATION_MANIFEST).write_bytes(assets._encoded(manifest))
    assert assets.generation_matches(root,manifest["generation_id"])
    return manifest["generation_id"]


def test_actual_all_seven_provider_closures_no_render_or_extra_static_reads(tmp_path,monkeypatch):
    known=tuple(generator._PROVIDER_RUNTIME_ASSETS)
    generation=fixture_install(tmp_path,known)
    before=snapshot(tmp_path)
    reads=[]
    original=closure._refresh_bytes
    def track(root,name,**kwargs):
        reads.append(name)
        return original(root,name,**kwargs)
    monkeypatch.setattr(closure,"_refresh_bytes",track)
    def no_render(*_args,**_kwargs):
        pytest.fail("preflight cannot render or re-bless runtime files")
    monkeypatch.setattr(generator,"write_all_generated",no_render)
    monkeypatch.setattr(generator,"generate_skill_markdown",no_render)
    monkeypatch.setattr(generator,"provider_runtime_asset_hashes",no_render)
    report=verify(tmp_path,generation)
    assert report["status"]=="owned_provider_generation_verified"
    assert report["generation_id"]==generation and report["capability_generation"]==CAPABILITY
    assert set(report["providers"])==set(known)
    for provider in known:
        marker=json.loads((tmp_path/marker_path(provider)).read_bytes())
        assert report["providers"][provider]["content_id"]==marker["content_id"]
        assert report["providers"][provider]["static_hashes"]=={
            name:marker["files"][name] for name in generator._PROVIDER_RUNTIME_ASSETS[provider]}
    assert sorted(reads)==sorted(runtime_path(provider,name) for provider in known
                                 for name in generator._PROVIDER_RUNTIME_ASSETS[provider])
    assert snapshot(tmp_path)==before


@pytest.mark.parametrize("kind",["changed","missing","hardlink","oversize","fifo","linked"])
def test_static_runtime_member_changed_or_nonordinary_refused(tmp_path,kind):
    import os
    generation=fixture_install(tmp_path)
    path=tmp_path/runtime_path("codex","hooks/codex_hook.py")
    old=path.read_bytes()
    if kind=="changed":
        path.write_bytes(b"human edit")
    elif kind=="missing":
        path.unlink()
    elif kind=="hardlink":
        os.link(path,tmp_path/"external-hardlink")
    elif kind=="oversize":
        path.write_bytes(b"x"*(assets._REFRESH_FILE_LIMIT+1))
    elif kind=="fifo":
        if not hasattr(os,"mkfifo"):
            pytest.skip("FIFO unavailable")
        path.unlink();os.mkfifo(path)
    else:
        other=tmp_path/"foreign";other.write_bytes(old);path.unlink()
        try:
            path.symlink_to(other)
        except OSError:
            pytest.skip("symlink unavailable")
    code=("generation_provider_static_changed" if kind in {"changed","missing"}
          else "generation_linked_target" if kind=="linked" else "generation_invalid_target")
    with refusal(code):
        verify(tmp_path,generation)
    assert assets.read_generation(tmp_path)["generation_id"]==generation


def test_default_setup_may_rebind_static_update_but_strict_preflight_never_adopts(tmp_path):
    generation=fixture_install(tmp_path)
    path=tmp_path/runtime_path("codex","hooks/codex_hook.py")
    path.write_bytes(b"# synthetic runtime replacement\n")
    with refusal("generation_provider_static_changed"):
        verify(tmp_path,generation)
    # Product setup's existing explicitly managed release update remains
    # unchanged. Only its new trusted generation can prove this static byte.
    newer=generator.write_all_generated(CFG,tmp_path)["generation"][0]
    assert newer!=generation and verify(tmp_path,newer)["generation_id"]==newer
    assert path.read_bytes()==b"# synthetic runtime replacement\n"


@pytest.mark.parametrize("kind",["bad_id","duplicate","schema_bool","wrong_contract","portable","other_generation",
                                   "missing_static","extra_static","missing_generated","bad_generated_hash",
                                   "invalid_hash","extra_field","nonfinite"])
def test_self_consistent_global_receipt_cannot_bless_invalid_provider_marker(tmp_path,kind):
    fixture_install(tmp_path)
    name=marker_path()
    marker=json.loads((tmp_path/name).read_bytes())
    static=next(iter(generator._PROVIDER_RUNTIME_ASSETS["codex"]))
    generated="skills/local-ai-orchestrator/SKILL.md"
    if kind=="bad_id":
        marker["content_id"]="0"*64
    elif kind=="schema_bool":
        marker["schema_version"]=True
    elif kind=="wrong_contract":
        marker["generator_contract"]=1
    elif kind=="portable":
        marker["capability_generation"]="portable"
    elif kind=="other_generation":
        marker["capability_generation"]="b"*64
    elif kind=="missing_static":
        marker["files"].pop(static)
    elif kind=="extra_static":
        marker["files"]["unowned.txt"]="c"*64
    elif kind=="missing_generated":
        marker["files"].pop(generated)
    elif kind=="bad_generated_hash":
        marker["files"][generated]="c"*64
    elif kind=="invalid_hash":
        marker["files"][static]="not-a-digest"
    elif kind=="extra_field":
        marker["extra"]=True
    raw=marker_bytes(marker,recompute=kind!="bad_id")
    if kind=="duplicate":
        raw=raw.rstrip()[:-1]+b',"schema_version":1}'
    elif kind=="nonfinite":
        raw=raw.rstrip()[:-1]+b',"extra":NaN}'
    generation=rebind_global(tmp_path,{name:raw})
    before=snapshot(tmp_path)
    with refusal("generation_provider_marker_invalid"):
        verify(tmp_path,generation)
    assert snapshot(tmp_path)==before


def test_global_and_provider_mirrored_skill_roster_cannot_omit_member(tmp_path):
    fixture_install(tmp_path)
    name=marker_path()
    marker=json.loads((tmp_path/name).read_bytes())
    member="skills/local-ai-orchestrator/references/tools.md"
    marker["files"].pop(member)
    generation=rebind_global(tmp_path,{name:marker_bytes(marker)},retired=[runtime_path("codex",member)])
    with refusal("generation_provider_marker_invalid"):
        verify(tmp_path,generation)


@pytest.mark.parametrize("kind",["missing_projection","wrong_projection","portable","missing_root_skill"])
def test_generation_must_be_actual_installed_projection_and_complete_base_skills(tmp_path,kind):
    fixture_install(tmp_path)
    if kind=="missing_projection":
        generation=rebind_global(tmp_path,{},retired=["generated/execution-capabilities.json"])
    elif kind=="wrong_projection":
        generation=rebind_global(tmp_path,{"generated/execution-capabilities.json":b'{"generation_id":"wrong"}'})
    elif kind=="portable":
        generation=rebind_global(tmp_path,{},capability="portable")
    else:
        generation=rebind_global(tmp_path,{},retired=["skills/local-ai-orchestrator/SKILL.md"])
    with refusal("generation_provider_profile_invalid"):
        verify(tmp_path,generation)


@pytest.mark.parametrize("kind",["new_provider","missing_owned_marker","unknown_owned_provider","non_directory"])
def test_known_provider_roster_cannot_be_adopted_changed_or_retired(tmp_path,kind):
    generation=fixture_install(tmp_path)
    if kind=="new_provider":
        (tmp_path/"plugins/claude/local-ai-hub").mkdir(parents=True)
    elif kind=="missing_owned_marker":
        generation=rebind_global(tmp_path,{},retired=[marker_path()])
    elif kind=="unknown_owned_provider":
        generation=rebind_global(tmp_path,{"plugins/human/local-ai-hub/SKILL.md":b"human"})
    else:
        p=tmp_path/"plugins/claude/local-ai-hub";p.parent.mkdir(parents=True);p.write_bytes(b"not directory")
    with refusal("generation_provider_roster_changed"):
        verify(tmp_path,generation)


def test_known_unowned_policy_preflight_refuses_without_touching_human_file(tmp_path):
    generation=fixture_install(tmp_path)
    policy=tmp_path/runtime_path("codex","AGENTS.md")
    policy.write_bytes(b"custom human instructions")
    before=snapshot(tmp_path)
    with refusal("generation_provider_unowned_target"):
        verify(tmp_path,generation)
    assert snapshot(tmp_path)==before


def test_unrelated_unowned_provider_and_custom_file_preserved_not_read(tmp_path,monkeypatch):
    generation=fixture_install(tmp_path)
    custom=tmp_path/runtime_path("codex","user-private.txt");custom.write_bytes(b"human")
    other=tmp_path/"plugins/custom/local-ai-hub";other.mkdir(parents=True)
    (other/"AGENTS.md").write_bytes(b"human")
    original=closure._refresh_bytes
    def check(root,name,**kwargs):
        assert "user-private" not in name and "plugins/custom/" not in name
        return original(root,name,**kwargs)
    monkeypatch.setattr(closure,"_refresh_bytes",check)
    before=snapshot(tmp_path)
    assert set(verify(tmp_path,generation)["providers"])=={"codex"}
    assert snapshot(tmp_path)==before


def test_valid_installed_no_provider_roster_and_bound_total_bytes(tmp_path,monkeypatch):
    empty=tmp_path/"empty"
    generation=fixture_install(empty,providers=())
    assert verify(empty,generation)["providers"]=={}
    full=tmp_path/"full";generation=fixture_install(full)
    monkeypatch.setattr(closure,"_REFRESH_TOTAL_LIMIT",1)
    with refusal("generation_provider_size_limit"):
        verify(full,generation)
