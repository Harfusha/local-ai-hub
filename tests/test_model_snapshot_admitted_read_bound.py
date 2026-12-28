"""Actual model identity reader on bounded synthetic ordinary files only."""
from pathlib import Path
import hashlib
import json
import os
import pytest
from local_ai_hub import model_file_identity as identity
from local_ai_hub.request_budget import BudgetExceededError

M = 1024 * 1024


def _counted(monkeypatch, file, on_read=None):
    real_open = Path.open
    reads=[]
    class Reader:
        def __init__(self, stream): self.stream=stream
        def __enter__(self):self.stream.__enter__();return self
        def __exit__(self,*args):return self.stream.__exit__(*args)
        def fileno(self):return self.stream.fileno()
        def read(self,requested):
            value=self.stream.read(requested)
            reads.append((requested,len(value)))
            if on_read is not None:on_read(real_open,len(reads))
            return value
    def opening(path,*args,**kwargs):
        stream=real_open(path,*args,**kwargs)
        return Reader(stream) if path==file and args and args[0]=="rb" else stream
    monkeypatch.setattr(Path,"open",opening)
    return reads


def _manifest(entries):
    return hashlib.sha256(json.dumps(entries,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()


def test_unchanged_exact_digest_order_size_and_zero_length(monkeypatch,tmp_path):
    p=tmp_path/"weights.bin";data=b"A"*(M+17);p.write_bytes(data)
    (tmp_path/"config.json").write_bytes(b"")
    reads=_counted(monkeypatch,p); observed={}
    result=identity.snapshot_digest_info(tmp_path,max_bytes=len(data),observed=observed)
    expected=_manifest([{"path":"config.json","size":0,"sha256":hashlib.sha256(b"").hexdigest()},
                        {"path":"weights.bin","size":len(data),"sha256":hashlib.sha256(data).hexdigest()}])
    assert result==(expected,len(data)) and identity.snapshot_still_matches(tmp_path,observed)
    assert reads==[(M,M),(17,17),(1,0)]


def test_growth_cannot_read_or_hash_beyond_admitted_size(monkeypatch,tmp_path):
    p=tmp_path/"weights.bin";p.write_bytes(b"A"*(2*M));observed={"unchanged":(1,)}
    def grow(opening,index):
        if index==1:
            with opening(p,"ab") as out:out.write(b"B"*(6*M))
    reads=_counted(monkeypatch,p,grow)
    real_hash=hashlib.sha256;hashed=[]
    class Digest:
        def __init__(self):self.digest=real_hash()
        def update(self,chunk):hashed.append(len(chunk));self.digest.update(chunk)
        def hexdigest(self):return self.digest.hexdigest()
    monkeypatch.setattr(identity.hashlib,"sha256",Digest)
    assert identity.snapshot_digest_info(tmp_path,max_bytes=2*M,observed=observed) is None
    assert observed=={"unchanged":(1,)} and reads==[(M,M),(M,M),(1,1)]
    assert hashed==[M,M]


def test_growth_then_restored_size_and_mtime_never_mints_wrong_digest(monkeypatch,tmp_path):
    p=tmp_path/"weights.bin";p.write_bytes(b"A"*64);stamp=p.stat();before=p.read_bytes();observed={}
    def change(opening,index):
        if index==1:
            with opening(p,"ab") as out:out.write(b"B"*64)
        elif index==2:
            with opening(p,"r+b") as out:out.truncate(64)
            os.utime(p,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    reads=_counted(monkeypatch,p,change)
    assert identity.snapshot_digest_info(tmp_path,max_bytes=64,observed=observed) is None
    assert reads==[(64,64),(1,1)] and observed=={} and p.read_bytes()==before
    assert p.stat().st_mtime_ns==stamp.st_mtime_ns


def test_short_read_never_forms_a_full_digest(monkeypatch,tmp_path):
    p=tmp_path/"weights.bin";p.write_bytes(b"A"*(2*M));observed={}
    def shrink(opening,index):
        if index==1:
            with opening(p,"r+b") as out:out.truncate(M+17)
    reads=_counted(monkeypatch,p,shrink)
    assert identity.snapshot_digest_info(tmp_path,max_bytes=2*M,observed=observed) is None
    assert reads==[(M,M),(M,17),(M-17,0)] and observed=={}


def test_replacement_same_size_mtime_is_still_refused(monkeypatch,tmp_path):
    p=tmp_path/"weights.bin";p.write_bytes(b"A"*64);stamp=p.stat()
    replacement=tmp_path.parent/(tmp_path.name+"-replacement");replacement.write_bytes(b"B"*64)
    os.utime(replacement,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    def change(_opening,index):
        if index==1:
            try:replacement.replace(p)
            except PermissionError:pytest.skip("filesystem denied replacement of an open ordinary file")
    reads=_counted(monkeypatch,p,change)
    assert identity.snapshot_digest_info(tmp_path,max_bytes=64) is None
    assert reads==[(64,64),(1,0)] and p.read_bytes()==b"B"*64


def test_declared_total_limit_still_rejects_before_open(monkeypatch,tmp_path):
    p=tmp_path/"weights.bin";p.write_bytes(b"A"*64)
    reads=_counted(monkeypatch,p)
    assert identity.snapshot_digest_info(tmp_path,max_bytes=63) is None and reads==[]


def test_cancellation_still_propagates_after_physical_chunk(monkeypatch,tmp_path):
    p=tmp_path/"weights.bin";p.write_bytes(b"A"*(2*M));observed={}
    reads=_counted(monkeypatch,p)
    def check():
        if reads:raise BudgetExceededError("synthetic cancelled")
    with pytest.raises(BudgetExceededError):identity.snapshot_digest_info(tmp_path,max_bytes=2*M,observed=observed,check=check)
    assert reads==[(M,M)] and observed=={}


@pytest.mark.parametrize("strong",[False,True])
def test_overrun_never_seeds_qualified_or_optional_weak_receipt(monkeypatch,tmp_path,strong):
    p=tmp_path/"weights.bin";p.write_bytes(b"A"*64);stamp=p.stat()
    cache=identity.ProcessModelVerificationCache();monkeypatch.setattr(identity,"MODEL_VERIFICATION_CACHE",cache)
    if strong:
        try:identity.model_file_stat_identity(p)
        except identity.ModelFileChangeTimeUnavailable:pytest.skip("reliable change time unavailable")
    else:
        def unavailable(*a,**kw):raise identity.ModelFileChangeTimeUnavailable("synthetic absent")
        monkeypatch.setattr(identity,"model_file_stat_identity",unavailable)
    def change(opening,index):
        if index==1:
            with opening(p,"ab") as out:out.write(b"B"*64)
        elif index==2:
            with opening(p,"r+b") as out:out.truncate(64)
            os.utime(p,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    reads=_counted(monkeypatch,p,change)
    assert identity.snapshot_digest_info_for_load(tmp_path,max_bytes=64) is None
    assert reads==[(64,64),(1,1)] and not cache._verified
    result=identity.snapshot_digest_info_for_load(tmp_path,max_bytes=64)
    assert result is not None and result[0][1]==64 and result[1]()
    assert reads[2:]==[(64,64),(1,0)]
    if strong:
        again=identity.snapshot_digest_info_for_load(tmp_path,max_bytes=64)
        assert again is not None and again[0]==result[0] and again[1]() and len(reads)==4


def test_read_bound_is_raw_not_buffer_prefetch(monkeypatch,tmp_path):
    import io
    p=tmp_path/"weights.bin";p.write_bytes(b"abc")
    original=Path.open;raw=[]
    def opening(path,*args,**kwargs):
        stream=original(path,*args,**kwargs)
        if path==p and args and args[0]=="rb":raw.append(isinstance(stream,io.FileIO))
        return stream
    monkeypatch.setattr(Path,"open",opening)
    assert identity.snapshot_digest_info(tmp_path,max_bytes=3) is not None
    assert raw==[True]
