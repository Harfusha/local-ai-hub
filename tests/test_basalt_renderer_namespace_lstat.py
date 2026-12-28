"""Portable actual pinned renderer namespace observation; no native services."""
import os
import stat
from pathlib import Path
from types import SimpleNamespace
import pytest
from local_ai_hub import basalt_identity as ident
from test_basalt_minicpm_experimental import pinned_mini


@pytest.mark.parametrize("pinned_mini", [346], indirect=True)
def test_renderer_namespace_one_classification_preserves_all_receipts(pinned_mini, monkeypatch):
    cfg, proof, _receipt = pinned_mini
    root = cfg.executable.parent.parent
    known = ident._mini_renderer_names(root)
    assert len(known) == 346
    calls={"stat":0,"lstat":0,"receipt":0}
    original_stat=Path.stat
    original_valid=ident.valid_basalt_file_receipt
    def counted(path,*args,**kwargs):
        if path.is_relative_to(root):
            calls["stat" if kwargs.get("follow_symlinks",True) else "lstat"]+=1
        return original_stat(path,*args,**kwargs)
    def verified(*a,**k):
        calls["receipt"]+=1
        return original_valid(*a,**k)
    monkeypatch.setattr(Path,"stat",counted)
    monkeypatch.setattr(ident,"valid_basalt_file_receipt",verified)
    monkeypatch.setattr(ident,"verify_basalt_file",lambda *a,**k:pytest.fail("hot artifact SHA"))
    assert ident._mini_renderer_names(root)==known
    observed=calls.copy()
    assert ident.valid_minicpm_identity_proof(cfg,proof)
    assert calls["receipt"]==348
    print("namespace metadata calls",observed,"full receipts",calls["receipt"])
    # The 346 files and three directories (serve, model, fixture) each
    # require one classification. Allow a few traversal metadata calls,
    # but no redundant per-file type/size checks.
    assert observed["stat"] <= 4
    assert 349 <= observed["lstat"] <= 353


@pytest.mark.parametrize("case", ["add", "remove", "rename", "oversize", "file_link", "dir_link",
                                  "fifo", "root_file", "bytecode", "empty_dir"])
def test_renderer_namespace_changes_fail_closed_or_preserve_ignored_entries(pinned_mini, case):
    cfg, proof, _receipt = pinned_mini
    root=cfg.executable.parent.parent
    serve=root/"serve"; file=serve/"models/minicpm5.py"
    if case=="add":
        (serve/"extra.py").write_bytes(b"extra")
    elif case=="remove":
        file.unlink()
    elif case=="rename":
        file.rename(serve/"models/renamed.py")
    elif case=="oversize":
        with file.open("r+b") as handle: handle.truncate((8<<20)+1)
    elif case=="file_link":
        original=serve/"server.py"
        file.unlink()
        try:
            file.symlink_to(original)
        except OSError:
            if os.name == "nt":
                pytest.skip("native Windows symlink creation unavailable")
            raise
    elif case=="dir_link":
        try:
            (serve/"linked").symlink_to(serve/"models",target_is_directory=True)
        except OSError:
            if os.name == "nt":
                pytest.skip("native Windows symlink creation unavailable")
            raise
    elif case=="fifo":
        if not hasattr(os,"mkfifo"):pytest.skip("POSIX FIFO test")
        os.mkfifo(serve/"not_regular")
    elif case=="root_file":
        (root/"uv.lock").unlink();(root/"uv.lock").mkdir()
    elif case=="bytecode":
        cache=serve/"__pycache__";cache.mkdir();(cache/"ignored.pyc").write_bytes(b"ignored")
    elif case=="empty_dir":
        (serve/"empty").mkdir()
    assert ident.valid_minicpm_identity_proof(cfg,proof) is (case in {"bytecode","empty_dir"})


@pytest.mark.parametrize("kind,mode,attributes,tag", [
    ("junction",stat.S_IFDIR,0x400,0xA0000003),
    ("symlink_dir",stat.S_IFDIR,0x400,0xA000000C),
    ("unknown_reparse",stat.S_IFREG,0x400,0x80000042),
    ("attr_only",stat.S_IFREG,0x400,0),
    ("tag_only",stat.S_IFDIR,0,0xA0000003),
])
def test_reported_windows_reparse_metadata_is_never_an_ordinary_renderer_entry(
    pinned_mini,monkeypatch,kind,mode,attributes,tag
):
    """Simulated lstat result; native Windows junction creation is separate."""
    cfg,proof,_receipt=pinned_mini
    root=cfg.executable.parent.parent
    target=root/"serve/models" if mode==stat.S_IFDIR else root/"serve/models/minicpm5.py"
    original=Path.lstat
    def report(path,*a,**k):
        info=original(path,*a,**k)
        if path==target:
            return SimpleNamespace(st_mode=mode,st_size=info.st_size,st_file_attributes=attributes,st_reparse_tag=tag)
        return info
    monkeypatch.setattr(Path,"lstat",report)
    assert not ident.valid_minicpm_identity_proof(cfg,proof)

@pytest.mark.skipif(os.name != "nt",reason="native Windows junction witness")
def test_native_windows_junction_is_not_a_renderer_entry(pinned_mini,tmp_path):
    import subprocess
    from local_ai_hub.process_utils import hidden_run_kwargs
    cfg,proof,_receipt=pinned_mini
    root=cfg.executable.parent.parent
    external=tmp_path/"junction_target"
    external.mkdir()
    sentinel=external/"untouched.txt"
    sentinel.write_bytes(b"synthetic")
    junction=root/"serve"/"junction"
    result=subprocess.run(["cmd.exe","/d","/c","mklink","/J",str(junction),str(external)],
                          capture_output=True,text=True,timeout=10,**hidden_run_kwargs())
    if result.returncode != 0:
        pytest.skip("native Windows junction creation unavailable")
    try:
        info=junction.lstat()
        assert info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        assert info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
        assert not ident.valid_minicpm_identity_proof(cfg,proof)
        assert sentinel.read_bytes()==b"synthetic"
    finally:
        junction.rmdir()
    assert ident.valid_minicpm_identity_proof(cfg,proof)
