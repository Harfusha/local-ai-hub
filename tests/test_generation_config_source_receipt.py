from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from local_ai_hub import config
from local_ai_hub.file_locks import exclusive_file_update


def write_config(tmp_path, *, managed=False):
    defaults = tmp_path / "defaults.toml"
    defaults.write_bytes(Path(config.__file__).with_name("defaults.toml").read_bytes())
    user = tmp_path / "config.toml"
    user.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[hardware]\nprofile = "cpu"\nauto_tune = false\n'
        '[ollama]\nenabled = true\n'
        '[headless]\nmanage_ollama = ' + ("true" if managed else "false") + '\n'
        '[setup]\ninstall_dir = "$GENERATION_FIXTURE_ROOT"\n',
        encoding="utf-8",
    )
    return defaults, user, config.runtime_override_path(user)


def load_receipt(user):
    receipts = []
    data = config.load_config(user, probe_hardware=False, include_capability_evidence=False,
                              generation_source_receipt=receipts)
    assert len(receipts) == 1
    return data, receipts[0]


def verify(receipt, revision=None):
    with exclusive_file_update(receipt.paths[2], reentrant=True):
        return config.verify_generation_config_source(
            receipt, expected_revision=receipt.override_revision if revision is None else revision)


def refused(code):
    return pytest.raises(config.GenerationConfigReceiptError, match=f"^{code}$")


def test_actual_rendered_advice_can_change_without_static_capability_revision(tmp_path, monkeypatch):
    from local_ai_hub.generator import generate_skill_markdown
    monkeypatch.setenv("GENERATION_FIXTURE_ROOT", str(tmp_path / "synthetic-install"))
    defaults, user, runtime = write_config(tmp_path)
    one, before = load_receipt(user)
    assert verify(before) is None
    original = generate_skill_markdown(one)
    user.write_text(user.read_text().replace("manage_ollama = false", "manage_ollama = true"))
    two, after = load_receipt(user)
    assert one["_static_capability_config_revision"] == two["_static_capability_config_revision"]
    assert before.semantic_revision != after.semantic_revision
    assert "leaves an explicitly enabled Ollama user-managed" in original
    assert "Ollama is owned by the Local AI Hub supervisor" in generate_skill_markdown(two)
    with refused("generation_config_source_changed"):
        verify(before)
    assert verify(after) is None


def test_capture_uses_same_read_bytes_and_no_public_full_digest(tmp_path, monkeypatch):
    defaults, user, runtime = write_config(tmp_path)
    original = config._read_toml
    observations = []
    def track(path, **kwargs):
        observations.append((path, kwargs.get("capture_digest") is not None))
        return original(path, **kwargs)
    monkeypatch.setattr(config, "_read_toml", track)
    data, receipt = load_receipt(user)
    assert observations == [(defaults, True), (user, True), (runtime, True)]
    expected = tuple(hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
                     for path in (defaults, user, runtime))
    assert receipt.layer_digests == expected and receipt.paths == (defaults, user, runtime)
    assert receipt.override_revision == config.runtime_override_revision(user)
    assert not any(key.startswith("_generation_config") for key in data)
    assert receipt.semantic_revision not in repr(receipt)
    assert str(user) not in repr(receipt)


def test_ordinary_config_load_has_no_new_digest_or_receipt_reads(tmp_path, monkeypatch):
    defaults, user, runtime = write_config(tmp_path)
    original = config._read_toml
    calls=[]
    def track(path, **kwargs):
        assert kwargs.get("capture_digest") is None
        calls.append(path)
        return original(path, **kwargs)
    monkeypatch.setattr(config, "_read_toml", track)
    def never(*_args):
        pytest.fail("ordinary config load must not hash full generation layers")
    monkeypatch.setattr(config, "_generation_config_semantic_revision", never)
    config.load_config(user, probe_hardware=False, include_capability_evidence=False)
    assert calls == [defaults,user,runtime]


@pytest.mark.parametrize("layer", [0,1,2])
def test_exact_layer_bytes_changed_even_if_semantics_equal(tmp_path, layer):
    defaults,user,runtime=write_config(tmp_path)
    runtime.write_text("[local_ai_hub]\nconfig_schema_version=1\n")
    _, receipt=load_receipt(user)
    path=(defaults,user,runtime)[layer]
    path.write_bytes(path.read_bytes()+b"\n# formatting only\n")
    new_config,new_receipt=load_receipt(user)
    assert receipt.semantic_revision==new_receipt.semantic_revision
    assert receipt.layer_digests[layer]!=new_receipt.layer_digests[layer]
    with refused("generation_config_source_changed"):
        verify(receipt)


def test_absent_runtime_distinct_from_empty_even_same_override_revision(tmp_path):
    _, user, runtime = write_config(tmp_path)
    _, receipt=load_receipt(user)
    assert receipt.layer_digests[2] is None
    runtime.write_bytes(b"")
    assert receipt.override_revision==config.runtime_override_revision(user)
    with refused("generation_config_source_changed"):
        verify(receipt)


def test_saved_revision_not_active_until_actual_load_and_reset(tmp_path):
    _, user, runtime=write_config(tmp_path)
    _, initial=load_receipt(user)
    old=initial.override_revision
    config.save_runtime_overrides(user,{"features":{"tasks":False}},expected_revision=old)
    changed=config.runtime_override_revision(user)
    assert changed!=old
    with refused("generation_config_not_active"):
        verify(initial,changed)
    with refused("generation_config_source_changed"):
        verify(initial,old)
    active,receipt=load_receipt(user)
    assert active["features"]["tasks"] is False
    assert verify(receipt,changed) is None
    config.save_runtime_overrides(user,{},reset=True,expected_revision=changed)
    assert config.runtime_override_revision(user)==old
    with refused("generation_config_not_active"):
        verify(receipt,old)
    _, reset=load_receipt(user)
    assert verify(reset,old) is None


def test_same_bytes_changed_environment_refuses_semantic_revalidation(tmp_path, monkeypatch):
    _, user, _=write_config(tmp_path)
    monkeypatch.setenv("GENERATION_FIXTURE_ROOT", str(tmp_path/"one"))
    one,receipt=load_receipt(user)
    monkeypatch.setenv("GENERATION_FIXTURE_ROOT", str(tmp_path/"two"))
    two,after=load_receipt(user)
    assert receipt.layer_digests==after.layer_digests
    assert one["setup"]["install_dir"] != two["setup"]["install_dir"]
    with refused("generation_config_source_changed"):
        verify(receipt)


def test_stable_environment_parity_repeated_literal_and_missing_default(tmp_path, monkeypatch):
    _, user, runtime=write_config(tmp_path)
    root=str(tmp_path/"literal")
    monkeypatch.setenv("GENERATION_FIXTURE_ROOT",root)
    monkeypatch.delenv("GENERATION_FIXTURE_MISSING",raising=False)
    user.write_text(user.read_text()+
        '\n[fixture_metadata]\nfirst="$GENERATION_FIXTURE_ROOT"\n'
        'second=["$GENERATION_FIXTURE_ROOT","$GENERATION_FIXTURE_MISSING"]\n')
    ordinary=config.load_config(user,probe_hardware=False,include_capability_evidence=False)
    expand=config._expand
    actual_calls=[]
    def track(value):
        if value=="$GENERATION_FIXTURE_ROOT":
            actual_calls.append(value)
        return expand(value)
    monkeypatch.setattr(config,"_expand",track)
    loaded,receipt=load_receipt(user)
    assert loaded==ordinary
    assert loaded["fixture_metadata"]=={
        "first":root,"second":[root,"$GENERATION_FIXTURE_MISSING"]}
    # Both effective config and receipt use the one actual expansion for this
    # repeated declaration literal; static capability tables do not include it.
    assert len(actual_calls)==1
    assert verify(receipt) is None


def test_full_layers_cover_shadowed_values_without_changing_effective_config(tmp_path, monkeypatch):
    _,user,runtime=write_config(tmp_path)
    monkeypatch.setenv("GENERATION_SHADOWED",str(tmp_path/"first"))
    user.write_text(user.read_text()+'\n[fixture_metadata]\nshadow="$GENERATION_SHADOWED"\n')
    runtime.write_text('[local_ai_hub]\nconfig_schema_version=1\n'
                       '[fixture_metadata]\nshadow="override"\n')
    old,receipt=load_receipt(user)
    assert old["fixture_metadata"]["shadow"]=="override"
    monkeypatch.setenv("GENERATION_SHADOWED",str(tmp_path/"second"))
    current,after=load_receipt(user)
    assert current==old and receipt.layer_digests==after.layer_digests
    assert receipt.semantic_revision!=after.semantic_revision
    with refused("generation_config_source_changed"):
        verify(receipt)
    assert verify(after) is None


def test_laya_exact_hash_overwrite_keeps_actual_expansion_and_stable_parity(tmp_path, monkeypatch):
    _,user,runtime=write_config(tmp_path)
    sha="a"*64
    monkeypatch.setenv("GENERATION_FIXTURE_SHA",sha)
    user.write_text(user.read_text()+
        '\n[laya.runtime]\nhf_sha256={"model.safetensors"="$GENERATION_FIXTURE_SHA",'
        '"tokenizer/tokenizer.json"="$GENERATION_FIXTURE_SHA","old-only.json"="$GENERATION_FIXTURE_SHA"}\n')
    runtime.write_text('[local_ai_hub]\nconfig_schema_version=1\n[laya.runtime]\n'
        'hf_sha256={"model.safetensors"="$GENERATION_FIXTURE_SHA",'
        '"tokenizer/tokenizer.json"="$GENERATION_FIXTURE_SHA"}\n')
    ordinary=config.load_config(user,probe_hardware=False,include_capability_evidence=False)
    active,receipt=load_receipt(user)
    assert active==ordinary
    assert active["laya"]["runtime"]["hf_sha256"]=={
        "model.safetensors":sha,"tokenizer/tokenizer.json":sha}
    assert verify(receipt) is None
    monkeypatch.setenv("GENERATION_FIXTURE_SHA","b"*64)
    with refused("generation_config_source_changed"):
        verify(receipt)


def test_cooperating_override_writer_waits_for_existing_config_lock(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    _, user, runtime=write_config(tmp_path)
    _,receipt=load_receipt(user)
    started=threading.Event()
    finished=threading.Event()
    def writer():
        started.set()
        try:
            config.save_runtime_overrides(user,{"features":{"tasks":False}},
                                          expected_revision=receipt.override_revision)
        finally:
            finished.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with exclusive_file_update(runtime,reentrant=True):
            future=pool.submit(writer)
            assert started.wait(1)
            assert not finished.wait(0.05)
            config.verify_generation_config_source(receipt,expected_revision=receipt.override_revision)
            assert not runtime.exists()
        future.result(timeout=2)
    assert finished.is_set()
    with refused("generation_config_not_active"):
        verify(receipt,config.runtime_override_revision(user))


def test_optional_unsupported_semantic_value_does_not_break_config_load(tmp_path):
    _, user, _=write_config(tmp_path)
    user.write_text(user.read_text()+"\n[fixture_metadata]\nstart = 2026-12-28\n")
    receipts=[]
    loaded=config.load_config(user,probe_hardware=False,include_capability_evidence=False,
                              generation_source_receipt=receipts)
    assert loaded["fixture_metadata"]["start"].year==2026 and not receipts
    with refused("generation_config_source_unavailable"):
        config.verify_generation_config_source(None,expected_revision="0"*64)


@pytest.mark.parametrize("kind", ["linked", "hardlink", "oversize", "fifo"])
def test_source_revalidation_refuses_nonordinary_or_unbounded_layers(tmp_path, kind):
    import os
    defaults, user, runtime=write_config(tmp_path)
    _,receipt=load_receipt(user)
    original=user.read_bytes()
    if kind=="linked":
        external=tmp_path/"other.toml";external.write_bytes(original);user.unlink()
        try:
            user.symlink_to(external)
        except OSError:
            pytest.skip("symlink unavailable")
    elif kind=="hardlink":
        os.link(user,tmp_path/"other.toml")
    elif kind=="oversize":
        user.write_bytes(b"x"*(config._GENERATION_CONFIG_LAYER_LIMIT+1))
    else:
        if not hasattr(os,"mkfifo"):
            pytest.skip("FIFO unavailable")
        user.unlink();os.mkfifo(user)
    with refused("generation_config_source_linked" if kind=="linked" else "generation_config_source_invalid"):
        verify(receipt)


def test_revalidation_is_read_only_without_hardware_or_projection_reloads(tmp_path, monkeypatch):
    from local_ai_hub import hardware, model_capability_matrix
    _, user, _=write_config(tmp_path)
    _,receipt=load_receipt(user)
    def never(*_args,**_kwargs):
        pytest.fail("revalidation must not probe or load projection")
    monkeypatch.setattr(hardware,"detect_hardware",never)
    monkeypatch.setattr(model_capability_matrix,"load_capability_projections",never)
    before={p:p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    assert verify(receipt) is None
    assert all(p.read_bytes()==b for p,b in before.items())


def test_actual_app_startup_captures_receipt_before_runtime_initialization(tmp_path, monkeypatch):
    from local_ai_hub import app_runtime, hardware
    _, user, _=write_config(tmp_path)
    calls=[]
    def detect(profile="auto",**_kwargs):
        calls.append(profile)
        return {"profile":"cpu","gpus":[],"npus":[]}
    monkeypatch.setattr(hardware,"detect_hardware",detect)
    class StopBeforeRuntime(Exception):
        pass
    def stop(*_args,**_kwargs):
        raise StopBeforeRuntime()
    monkeypatch.setattr(app_runtime,"DesktopUpdates",stop)
    owner=object.__new__(app_runtime.AppRuntimeMixin)
    with pytest.raises(StopBeforeRuntime):
        owner.__init__(str(user))
    receipt=owner._generation_config_source_receipt
    assert isinstance(receipt,config.GenerationConfigSourceReceipt)
    assert len(calls)==1 and verify(receipt) is None
    assert receipt.semantic_revision not in str(owner.config)


@pytest.mark.parametrize("restore_before_return", [False, True])
def test_actual_load_binds_consumed_expansion_even_on_environment_aba(tmp_path, monkeypatch, restore_before_return):
    from local_ai_hub import hardware, model_capability_matrix
    _,user,_=write_config(tmp_path)
    first, consumed = str(tmp_path/"one"), str(tmp_path/"late")
    monkeypatch.setenv("GENERATION_FIXTURE_ROOT",first)
    def detect(profile="auto",**_kwargs):
        monkeypatch.setenv("GENERATION_FIXTURE_ROOT",consumed)
        return {"profile":"cpu","gpus":[],"npus":[]}
    monkeypatch.setattr(hardware,"detect_hardware",detect)
    original=model_capability_matrix.load_capability_projections
    def observe(data,**kwargs):
        assert data["setup"]["install_dir"] == consumed
        if restore_before_return:
            monkeypatch.setenv("GENERATION_FIXTURE_ROOT",first)
        return original(data,**kwargs)
    monkeypatch.setattr(model_capability_matrix,"load_capability_projections",observe)
    receipts=[]
    loaded=config.load_config(user,probe_hardware=True,include_capability_evidence=False,
                              generation_source_receipt=receipts)
    assert loaded["setup"]["install_dir"]==consumed and len(receipts)==1
    receipt=receipts[0]
    if not restore_before_return:
        assert verify(receipt) is None
        monkeypatch.setenv("GENERATION_FIXTURE_ROOT",first)
    with refused("generation_config_source_changed"):
        verify(receipt)
    monkeypatch.setenv("GENERATION_FIXTURE_ROOT",consumed)
    assert verify(receipt) is None
