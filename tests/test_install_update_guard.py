from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import builtins
import importlib.util
import json
from pathlib import Path
import threading

import pytest

from local_ai_hub import install_update_guard as shared
from tools import update_transaction as setup


@pytest.fixture(params=["setup","shared"])
def lock(request):
    return setup.installation_update_lock if request.param=="setup" else shared.installation_update_lock


def test_same_lock_and_recovery_paths(tmp_path,lock):
    install=tmp_path/"install"
    install.mkdir()
    original=install/"settings.toml"
    original.write_bytes(b"fixture")
    lock_path=tmp_path/".install.hub-install.lock"
    with lock(install):
        assert lock_path.is_file()
        assert tuple(install.iterdir())==(original,)
        assert setup.update_recovery_path(install)==shared.update_recovery_path(install)==tmp_path/".install.auto-update-recovery"
    assert original.read_bytes()==b"fixture"
    assert not (tmp_path/".install.hub-install.lock.lock").exists()


@pytest.mark.parametrize("existing", [False,True])
def test_existing_setup_fresh_parent_behavior_unchanged(tmp_path,lock,existing):
    parent=tmp_path/"parent"
    install=parent/"install"
    if existing:
        install.mkdir(parents=True)
    with lock(install):
        assert parent.is_dir()
    assert install.exists()==existing
    assert (parent/".install.hub-install.lock").is_file()


@pytest.mark.parametrize("kind", ["file","directory","link"])
def test_recovery_marker_blocks_both_entrypoints(tmp_path,lock,kind):
    install=tmp_path/"install";install.mkdir()
    recovery=shared.update_recovery_path(install)
    if kind=="file":
        recovery.write_bytes(b"fixture recovery")
    elif kind=="directory":
        recovery.mkdir()
    else:
        try:
            recovery.symlink_to(tmp_path/"absent")
        except OSError:
            pytest.skip("symlink unavailable")
    with pytest.raises(RuntimeError,match="previous update requires recovery"):
        with lock(install):
            pytest.fail("recovery marker cannot authorize entry")


@pytest.mark.parametrize(("status","backup","admitted"), [
    ("missing","missing",False),("missing","empty",True),("missing","nonempty",False),
    ("staging","missing",True),("staging","empty",True),("staging","nonempty",False),
    ("rolled_back","missing",True),("rolled_back","empty",True),("rolled_back","nonempty",False),
    ("committed","missing",True),("committed","nonempty",True),
    ("swapping","missing",False),("swapping","empty",False),
    ("other_install","empty",False),("malformed","empty",False),
    ("array","empty",False),("staging","file",False),
])
def test_pending_payload_matrix_preserves_installer_contract(tmp_path,lock,status,backup,admitted):
    install=tmp_path/"install";install.mkdir()
    stage=tmp_path/".install.update-stage-fixture";stage.mkdir()
    journal=stage/"transaction.json"
    backup_path=stage/"backup"
    if status=="malformed":
        journal.write_text("{",encoding="utf-8")
    elif status=="array":
        journal.write_text("[]",encoding="utf-8")
    elif status!="missing":
        journal.write_text(json.dumps({"install":str(tmp_path/"unrelated") if status=="other_install" else str(install),
                                       "status":"staging" if status=="other_install" else status}))
    if backup=="file":
        backup_path.write_bytes(b"fixture")
    elif backup!="missing":
        backup_path.mkdir()
        if backup=="nonempty":
            (backup_path/"previous").write_bytes(b"prior")
    before={str(p.relative_to(stage)):p.read_bytes() for p in stage.rglob("*") if p.is_file()}
    if admitted:
        with lock(install):
            pass
    else:
        with pytest.raises(RuntimeError,match="previous install transaction requires recovery"):
            with lock(install):
                pytest.fail("unresolved update must refuse entry")
    assert before=={str(p.relative_to(stage)):p.read_bytes() for p in stage.rglob("*") if p.is_file()}
    assert stage.exists()


@pytest.mark.parametrize("kind",["root","parent","stage","journal","backup"])
def test_every_linked_install_transaction_authority_refused(tmp_path,lock,kind):
    install=tmp_path/"install";install.mkdir()
    other=tmp_path/"outside";other.mkdir()
    sentinel=other/"sentinel";sentinel.write_bytes(b"preserve")
    try:
        if kind=="root":
            alias=tmp_path/"alias";alias.symlink_to(install,target_is_directory=True);install=alias
        elif kind=="parent":
            alias=tmp_path/"alias";alias.symlink_to(tmp_path,target_is_directory=True);install=alias/"install"
        else:
            stage=tmp_path/".install.update-stage-fixture"
            if kind=="stage":
                stage.symlink_to(other,target_is_directory=True)
            else:
                stage.mkdir()
                journal=stage/"transaction.json"
                payload=json.dumps({"install":str(install),"status":"staging"})
                if kind=="journal":
                    target=other/"manifest.json";target.write_text(payload)
                    journal.symlink_to(target)
                else:
                    journal.write_text(payload)
                    (stage/"backup").symlink_to(other,target_is_directory=True)
    except OSError:
        pytest.skip("symlink unavailable")
    error=ValueError if kind in {"root","parent"} else RuntimeError
    with pytest.raises(error):
        with lock(install):
            pytest.fail("linked authority must refuse")
    assert sentinel.read_bytes()==b"preserve"


def test_unrelated_sibling_not_an_install_transaction(tmp_path,lock):
    install=tmp_path/"install";install.mkdir()
    unrelated=tmp_path/".other.update-stage-fixture";unrelated.mkdir()
    (unrelated/"transaction.json").write_text("bad")
    with lock(install):
        pass
    assert (unrelated/"transaction.json").read_text()=="bad"


@pytest.mark.parametrize("holder",["setup","shared"])
def test_setup_and_runtime_contend_on_same_exact_file(tmp_path,holder):
    install=tmp_path/"install";install.mkdir()
    own=setup.installation_update_lock if holder=="setup" else shared.installation_update_lock
    other=shared.installation_update_lock if holder=="setup" else setup.installation_update_lock
    started=threading.Event()
    def attempt():
        started.set()
        with pytest.raises(TimeoutError):
            with other(install,timeout=.05):
                pytest.fail("separate lock allowed conflicting writer")
    with ThreadPoolExecutor(max_workers=1) as pool:
        with own(install):
            future=pool.submit(attempt)
            assert started.wait(1)
            future.result(timeout=2)
        with other(install,timeout=.1):
            pass
    assert {p.name for p in tmp_path.iterdir()}=={"install",".install.hub-install.lock"}


def test_setup_sibling_bootstrap_does_not_import_runtime_until_entry(tmp_path,monkeypatch):
    # This is the actual setup.py sibling module loading convention, before
    # SOURCE_ROOT/src insertion. No runtime package import is allowed here.
    import_original=builtins.__import__
    seen=[]
    def forbid(name,*args,**kwargs):
        if name.startswith("local_ai_hub"):
            seen.append(name)
            raise ImportError("fixture runtime not yet on sys.path")
        return import_original(name,*args,**kwargs)
    spec=importlib.util.spec_from_file_location("_fixture_setup_transaction",Path(setup.__file__))
    assert spec and spec.loader
    module=importlib.util.module_from_spec(spec)
    with monkeypatch.context() as patch:
        patch.setattr(builtins,"__import__",forbid)
        spec.loader.exec_module(module)
    assert not seen
    install=tmp_path/"install";install.mkdir()
    with module.installation_update_lock(install):
        assert (tmp_path/".install.hub-install.lock").is_file()


def _incomplete_recovery(install: Path) -> tuple[Path, dict[str, bytes]]:
    recovery = shared.update_recovery_path(install)
    venv = recovery / ".venv"
    (venv / "Scripts").mkdir(parents=True)
    (venv / "Lib" / "site-packages").mkdir(parents=True)
    files = {
        venv / "Scripts" / "python.exe": b"partial python payload",
        venv / "Lib" / "site-packages" / "partial.py": b"partial package payload",
    }
    for path, content in files.items():
        path.write_bytes(content)
    return recovery, {str(path.relative_to(recovery)): content for path, content in files.items()}


@pytest.mark.parametrize("lock", [setup.installation_update_lock, shared.installation_update_lock])
def test_explicit_archive_preserves_incomplete_recovery_bytes(tmp_path, lock):
    install = tmp_path / "install"
    install.mkdir()
    recovery, expected = _incomplete_recovery(install)
    calls = []

    with lock(
        install,
        archive_incomplete_recovery=True,
        recovery_archive_preflight=lambda: calls.append("verified"),
    ) as archived:
        assert not recovery.exists()
        assert archived is not None
        archive_path, digest = archived
        assert archive_path.is_dir()
        assert len(digest) == 64
        actual = {
            str(path.relative_to(archive_path)): path.read_bytes()
            for path in archive_path.rglob("*") if path.is_file()
        }
        assert actual == expected

    assert calls == ["verified"]
    assert not recovery.exists()


@pytest.mark.parametrize("lock", [setup.installation_update_lock, shared.installation_update_lock])
def test_failed_archive_preflight_leaves_recovery_untouched(tmp_path, lock):
    install = tmp_path / "install"
    install.mkdir()
    recovery, expected = _incomplete_recovery(install)

    def reject():
        raise RuntimeError("old service is not proven idle")

    with pytest.raises(RuntimeError, match="not proven idle"):
        with lock(
            install,
            archive_incomplete_recovery=True,
            recovery_archive_preflight=reject,
        ):
            pytest.fail("failed preflight must not enter the update")

    assert recovery.is_dir()
    assert {
        str(path.relative_to(recovery)): path.read_bytes()
        for path in recovery.rglob("*") if path.is_file()
    } == expected
    assert not tuple(recovery.parent.glob(recovery.name + ".incomplete-*"))


@pytest.mark.parametrize("lock", [setup.installation_update_lock, shared.installation_update_lock])
def test_complete_recovery_requires_normal_recovery_not_archive(tmp_path, lock):
    install = tmp_path / "install"
    install.mkdir()
    recovery, _ = _incomplete_recovery(install)
    venv = recovery / ".venv"
    (venv / "pyvenv.cfg").write_text("home = python", encoding="utf-8")
    (venv / "Lib" / "site-packages" / "local_ai_hub-8.2.1.dist-info").mkdir()

    with pytest.raises(RuntimeError, match="complete Hub venv"):
        with lock(
            install,
            archive_incomplete_recovery=True,
            recovery_archive_preflight=lambda: pytest.fail("complete recovery must not archive"),
        ):
            pytest.fail("complete recovery requires normal recovery")

    assert recovery.is_dir()
    assert (venv / "Scripts" / "python.exe").read_bytes() == b"partial python payload"


@pytest.mark.parametrize("lock", [setup.installation_update_lock, shared.installation_update_lock])
def test_unknown_recovery_contents_refuse_automatic_archive(tmp_path, lock):
    install = tmp_path / "install"
    install.mkdir()
    recovery, _ = _incomplete_recovery(install)
    extra = recovery / "unknown.txt"
    extra.write_bytes(b"keep")

    with pytest.raises(RuntimeError, match="unknown contents"):
        with lock(
            install,
            archive_incomplete_recovery=True,
            recovery_archive_preflight=lambda: pytest.fail("unknown contents must not be archived"),
        ):
            pytest.fail("unknown recovery contents must refuse")

    assert extra.read_bytes() == b"keep"
