"""Inert provisioning tests: fake artifacts only, no native/runtime/config changes."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch
import zipfile

import pytest

from local_ai_hub import nomic_cpu_runtime_provisioning as writer
from local_ai_hub.install_identity import InstallIdentityError, state_directory_lease
from local_ai_hub.managed_artifact_store import ManagedArtifactStore
from local_ai_hub.managed_runtime_archives import ManagedRuntimeArchiveError
from local_ai_hub.selected_pack_installer import PackMember


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _install(root, install_id):
    root.mkdir()
    (root / ".local-ai-hub-install-ownership.json").write_text(json.dumps({
        "schema_version": 1, "product": "local-ai-hub", "install_root": str(root),
        "install_id": install_id, "managed_paths": [],
    }), encoding="utf-8")


def _fixture(tmp_path, *, claimed=True, wrong_archive=False, cache_archive=True):
    install = tmp_path / "install"
    _install(install, "synthetic-install")
    state = tmp_path / "state"
    state.mkdir()
    if claimed:
        (state / ".local-ai-hub-state-owner.json").write_text(json.dumps({
            "schema_version": 1, "product": "local-ai-hub", "state_dir": str(state),
            "install_root": str(install), "install_id": "synthetic-install",
        }), encoding="utf-8")
    store = ManagedArtifactStore(tmp_path / "cas")
    payloads = {"llama-server.exe": b"inert server", "cpu.dll": b"inert library"}
    members = tuple(PackMember("runtime", name, len(data), _sha(data))
                    for name, data in sorted(payloads.items()))
    catalog = writer._digest([(m.name,m.size_bytes,m.sha256) for m in members])
    archive = tmp_path / "synthetic.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for name,data in payloads.items():
            raw = b"x"*len(data) if wrong_archive and name=="llama-server.exe" else data
            z.writestr("bin/"+name, raw)
    src = {"filename": archive.name, "size_bytes": archive.stat().st_size,
           "sha256": _sha(archive.read_bytes()), "source_url": "https://example.invalid/synthetic.zip",
           "source_revision": "a"*40, "attestation_url": "https://example.invalid/synthetic-attestation"}
    if cache_archive:
        store.import_file(archive, archive.name, expected_sha256=src["sha256"], size_bytes=src["size_bytes"])
    for member in members:
        # Seed correct member cache even when the archive member is wrong.
        local=tmp_path/member.name
        local.write_bytes(payloads[member.name])
        store.import_file(local,member.name,expected_sha256=member.sha256,size_bytes=member.size_bytes)
    spec=writer._RuntimeSpec("a"*40,members,(src,),catalog)
    return install,state,store,spec


@contextmanager
def _lease(state):
    with patch.dict(os.environ):
        os.environ.pop("LOCAL_AI_INSTALL_ROOT",None)
        with state_directory_lease(state, timeout=0) as lease:
            yield lease


def test_path_handle_identity_allows_only_windows_cross_api_ctime_delta(tmp_path):
    path = tmp_path / "identity.bin"
    path.write_bytes(b"real synthetic identity")
    path_identity = writer._file_identity(path)
    with path.open("rb") as stream:
        handle_identity = writer._handle_identity(stream)
    shifted_handle = handle_identity[:4] + (handle_identity[4] + 1,)
    assert writer._same_file_identity_across_apis(path_identity, shifted_handle, windows=True)
    assert not writer._same_file_identity_across_apis(path_identity, shifted_handle, windows=False)


def test_file_verifier_rejects_actual_handle_mutation(tmp_path, monkeypatch):
    path = tmp_path / "mutated.bin"
    original = b"original bytes"
    path.write_bytes(original)
    get_identity = writer._handle_identity
    calls = 0

    def mutate_after_open(stream):
        nonlocal calls
        calls += 1
        identity = get_identity(stream)
        if calls == 1:
            path.write_bytes(b"replacement content with a different size")
        return identity

    monkeypatch.setattr(writer, "_handle_identity", mutate_after_open)
    with pytest.raises(writer.NomicCpuProvisioningError):
        writer._verify_file(path, len(original), _sha(original))
    assert calls == 2
    assert path.read_bytes() != original


def test_file_verifier_rejects_actual_path_replacement(tmp_path, monkeypatch):
    path = tmp_path / "replaced.bin"
    replacement = tmp_path / "replacement.bin"
    original = b"original file bytes"
    path.write_bytes(original)
    get_identity = writer._file_identity
    calls = 0

    def replace_before_final_path_check(candidate):
        nonlocal calls
        calls += 1
        if calls == 2:
            replacement.write_bytes(b"different replacement bytes")
            os.replace(replacement, candidate)
        return get_identity(candidate)

    monkeypatch.setattr(writer, "_file_identity", replace_before_final_path_check)
    with pytest.raises(writer.NomicCpuProvisioningError):
        writer._verify_file(path, len(original), _sha(original))
    assert calls == 2
    assert path.read_bytes() == b"different replacement bytes"


def test_published_stock_definition_exact():
    spec=writer._stock_spec()
    assert len(spec.members)==51
    assert sum(m.size_bytes for m in spec.members)==553400344
    assert spec.catalog_roster_sha256=="df800bbaa81b6f1a5af1ccf295496e48d9d00c6463cd00c144bd995efd814421"
    assert spec.sources[0]["sha256"]=="8a5e9ba6ad4a54e07de13dfc000f5be6450e3fa6acf1bde15cc5c68eac809915"


def test_public_writer_requires_explicit_authorization():
    with pytest.raises(writer.NomicCpuProvisioningError,match="authorization_required"):
        writer.stage_nomic_cpu_runtime_candidate(Path("unused"),Path("unused"),None)


def test_manifest_candidate_exact_and_never_activates(tmp_path):
    install,state,store,spec=_fixture(tmp_path)
    with _lease(state) as lease:
        receipt=writer._stage_under_lease(lease,install,store,spec)
        stage=Path(receipt["candidate_dir"])
        raw=(stage/"runtime-manifest.json").read_bytes()
        manifest=json.loads(raw)
        assert set(manifest)=={"schema","backend","device","build","engine","engine_sha256","modules"}
        assert manifest["schema"]==1 and manifest["backend"]=="llama_cpp" and manifest["device"]=="cpu"
        assert manifest["build"]=="a"*8 and manifest["engine"]=="llama-server.exe"
        assert manifest["modules"]==[{"filename":m.name,"sha256":m.sha256} for m in spec.members]
        assert receipt["runtime_manifest_sha256"]==_sha(raw)
        # Exact staged bytes also satisfy the new private held-out reader's
        # complete-closure check. No real archive/runtime qualification implied.
        from local_ai_hub.nomic_cpu_candidate_registration import _verified_manifest
        profile = {"runtime": {"revision": spec.revision, "executable_sha256": manifest["engine_sha256"]},
                   "runtime_files": [(m.name, m.size_bytes, m.sha256) for m in spec.members]}
        assert _verified_manifest(raw, receipt["runtime_manifest_sha256"], profile) == manifest
        assert receipt["runtime_closure_sha256"]==writer._digest(manifest["modules"])
        assert receipt["runtime_catalog_roster_sha256"]==spec.catalog_roster_sha256
        assert len({receipt["runtime_manifest_sha256"],receipt["runtime_closure_sha256"],
                    receipt["runtime_catalog_roster_sha256"],receipt["declared_portable_capability_roster_sha256"]})==4
        assert receipt["status"]=="staged_pending_independent_review"
        assert receipt["archive_sha256_verified"] is True
        assert all(receipt[k] is False for k in ("native_executed","independently_reviewed",
            "publisher_attestation_independently_verified","runtime_active","activation_allowed","qualification_receipt_issued"))
        assert not Path(receipt["managed_runtime_path"]).exists()
        for m in spec.members:
            alias=store.find_verified_artifact(m.name,expected_sha256=m.sha256,size_bytes=m.size_bytes)
            assert os.path.samefile(stage/m.name,alias.path)
        with pytest.raises(writer.NomicCpuProvisioningError,match="candidate_exists_review_first"):
            writer._stage_under_lease(lease,install,store,spec)
        assert (stage/"runtime-manifest.json").read_bytes()==raw


def test_unclaimed_state_and_wrong_install_hold(tmp_path):
    install,state,store,spec=_fixture(tmp_path,claimed=False)
    with _lease(state) as lease:
        with pytest.raises(writer.NomicCpuProvisioningError,match="state_unclaimed"):
            writer._stage_under_lease(lease,install,store,spec)
    assert not (state/"runtime").exists()
    (state/".local-ai-hub-state-owner.json").write_text(json.dumps({
        "schema_version":1,"product":"local-ai-hub","state_dir":str(state),
        "install_id":"synthetic-install","install_root":str(install)}),encoding="utf-8")
    wrong=tmp_path/"other-install"
    _install(wrong,"other-install")
    with _lease(state) as lease:
        with pytest.raises(InstallIdentityError,match="does not own"):
            writer._stage_under_lease(lease,wrong,store,spec)
    assert not (state/"runtime").exists()


@pytest.mark.parametrize("kind", ["wrong_archive","missing_archive","wrong_roster"])
def test_source_and_roster_fail_before_candidate_creation(tmp_path,kind):
    install,state,store,spec=_fixture(tmp_path,wrong_archive=kind=="wrong_archive",cache_archive=kind!="missing_archive")
    if kind=="wrong_roster":
        spec=writer._RuntimeSpec(spec.revision,spec.members,spec.sources,"0"*64)
    with _lease(state) as lease:
        if kind=="wrong_archive":
            with pytest.raises(ManagedRuntimeArchiveError,match="member_import_failed:ArtifactIntegrityError"):
                writer._stage_under_lease(lease,install,store,spec)
        else:
            expected="verified_local_archive_required" if kind=="missing_archive" else "roster_invalid"
            with pytest.raises(writer.NomicCpuProvisioningError,match=expected):
                writer._stage_under_lease(lease,install,store,spec)
    assert not (state/"runtime").exists()


def test_manifest_publish_never_overwrites(tmp_path):
    stage=tmp_path/"candidate"
    stage.mkdir()
    sentinel=stage/"runtime-manifest.json"
    sentinel.write_bytes(b"existing")
    with pytest.raises(FileExistsError,match=""):
        writer._publish_manifest(stage,b"candidate")
    assert sentinel.read_bytes()==b"existing"
    assert list(stage.iterdir())==[sentinel]


def test_partial_stage_not_committed_and_retry_holds(tmp_path):
    install,state,store,spec=_fixture(tmp_path)
    original=os.link
    stage=state/"runtime"/("nomic-cpu-candidate-"+spec.catalog_roster_sha256)
    def link(source,destination,*args,**kwargs):
        if Path(destination)==stage/"llama-server.exe":
            raise OSError("injected partial failure")
        return original(source,destination,*args,**kwargs)
    with _lease(state) as lease:
        with patch.object(writer.os,"link",side_effect=link):
            with pytest.raises(OSError,match="injected partial failure"):
                writer._stage_under_lease(lease,install,store,spec)
        assert (stage/"cpu.dll").is_file()
        assert not (stage/"runtime-manifest.json").exists()
        assert not (state/"runtime"/"llama.cpp-nomic-cpu").exists()
        with pytest.raises(writer.NomicCpuProvisioningError,match="candidate_exists_review_first"):
            writer._stage_under_lease(lease,install,store,spec)
