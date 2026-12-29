"""Exact explicit Basalt verifier on small synthetic local files only."""
import hashlib
import io
import os
import time
from pathlib import Path
from types import SimpleNamespace
import pytest
from local_ai_hub import basalt_identity as bi

CHUNK=bi._CHUNK


def _reader(monkeypatch, file, on_read=None, on_open=None):
    real_open=Path.open; reads=[]; raw=[]
    class Reader:
        def __init__(self, stream): self.stream=stream
        def __enter__(self):self.stream.__enter__();return self
        def __exit__(self,*args):return self.stream.__exit__(*args)
        def fileno(self):return self.stream.fileno()
        def read(self,n):
            value=self.stream.read(n);reads.append((n,len(value)))
            if on_read:on_read(real_open,len(reads))
            return value
    def opening(path,*args,**kwargs):
        watched=(path==file and args and args[0]=="rb")
        if watched and on_open:on_open()
        stream=real_open(path,*args,**kwargs)
        if not watched:return stream
        raw.append(isinstance(stream,io.FileIO));return Reader(stream)
    monkeypatch.setattr(Path,"open",opening)
    return reads,raw


def _positive_file(p):
    from local_ai_hub.model_file_identity import ModelFileChangeTimeUnavailable
    try:bi._path_identity(p)
    except ModelFileChangeTimeUnavailable:pytest.skip("reliable local ChangeTime unavailable")


@pytest.mark.parametrize("size",[0,37,CHUNK+17])
def test_exact_unchanged_sha_receipt_and_stat_only_reuse(monkeypatch,tmp_path,size):
    p=tmp_path/"fixture.pack";data=b"A"*size;p.write_bytes(data);_positive_file(p)
    digest=hashlib.sha256(data).hexdigest();before=bi._path_identity(p)
    reads,raw=_reader(monkeypatch,p);checks=[]
    receipt=bi.verify_basalt_file(p,expected_sha256=digest,should_stop=lambda:checks.append(1) or False)
    remaining=size;expected=[]
    while remaining:
        n=min(CHUNK,remaining);expected.append((n,n));remaining-=n
    expected.append((1,0))
    assert receipt["sha256"]==digest and receipt["file_identity"]==before
    assert receipt["schema"]=="basalt-verified-file/1" and receipt["verified_at_ns"]>0
    assert reads==expected and raw==[True] and len(checks)==len(expected)
    reads.clear();assert bi.valid_basalt_file_receipt(p,receipt) and reads==[]


def test_growth_stops_at_exact_admitted_raw_bytes_and_hash(monkeypatch,tmp_path):
    p=tmp_path/"fixture.pack";p.write_bytes(b"A"*CHUNK);_positive_file(p)
    def grow(opening,index):
        if index==1:
            with opening(p,"ab") as fp:fp.write(b"B"*(2*CHUNK))
    reads,raw=_reader(monkeypatch,p,grow);original=hashlib.sha256;hashed=[]
    class Digest:
        def __init__(self):self.inner=original()
        def update(self,chunk):hashed.append(len(chunk));self.inner.update(chunk)
        def hexdigest(self):return self.inner.hexdigest()
    monkeypatch.setattr(bi.hashlib,"sha256",Digest)
    with pytest.raises(ValueError,match="changed during hashing"):bi.verify_basalt_file(p)
    assert reads==[(CHUNK,CHUNK),(1,1)] and raw==[True] and hashed==[CHUNK]


def test_short_or_truncated_read_never_verifies(tmp_path,monkeypatch):
    p=tmp_path/"fixture.pack";p.write_bytes(b"A"*(CHUNK+31));_positive_file(p)
    def shrink(opening,index):
        if index==1:
            with opening(p,"r+b") as f:f.truncate(CHUNK+7)
    reads,raw=_reader(monkeypatch,p,shrink)
    with pytest.raises(ValueError,match="changed during hashing"):bi.verify_basalt_file(p)
    assert reads==[(CHUNK,CHUNK),(31,7),(24,0)] and raw==[True]


def test_replacement_before_open_refuses_without_read(monkeypatch,tmp_path):
    p=tmp_path/"fixture.pack";p.write_bytes(b"A"*37);_positive_file(p);before=p.stat()
    other=tmp_path/"replacement";other.write_bytes(b"B"*37);os.utime(other,ns=(before.st_atime_ns,before.st_mtime_ns))
    reads,_raw=_reader(monkeypatch,p,on_open=lambda:other.replace(p))
    with pytest.raises(ValueError,match="changed before hashing"):bi.verify_basalt_file(p)
    assert reads==[]


def test_same_size_restored_mtime_still_fails_strong_path_fence(monkeypatch,tmp_path):
    p=tmp_path/"fixture.pack";p.write_bytes(b"A"*37);_positive_file(p);before=p.stat()
    def rewrite(opening,index):
        if index==1:
            time.sleep(.02)
            with opening(p,"r+b") as f:f.write(b"B"*37)
            os.utime(p,ns=(before.st_atime_ns,before.st_mtime_ns))
    reads,raw=_reader(monkeypatch,p,rewrite)
    with pytest.raises(ValueError,match="changed during hashing"):bi.verify_basalt_file(p)
    assert reads==[(37,37),(1,0)] and raw==[True]
    assert p.stat().st_size==37 and p.stat().st_mtime_ns==before.st_mtime_ns


@pytest.mark.parametrize("cancelled",[True,False])
def test_cancellation_and_deadline_rechecked_before_more_bytes(monkeypatch,tmp_path,cancelled):
    p=tmp_path/"fixture.pack";p.write_bytes(b"A"*(CHUNK+17));_positive_file(p);now=[100.]
    def elapsed(_opening,index):
        if index==1:now[0]+=2.
    reads,raw=_reader(monkeypatch,p,elapsed)
    monkeypatch.setattr(bi,"time",SimpleNamespace(monotonic=lambda:now[0],time_ns=time.time_ns))
    exc=InterruptedError if cancelled else TimeoutError
    with pytest.raises(exc):
        bi.verify_basalt_file(p,deadline=101.,should_stop=(lambda:now[0]>100.) if cancelled else None)
    assert reads==[(CHUNK,CHUNK)] and raw==[True]


def test_expected_digest_mismatch_and_final_path_replacement_unchanged(monkeypatch,tmp_path):
    p=tmp_path/"fixture.pack";p.write_bytes(b"A"*37);_positive_file(p)
    with pytest.raises(ValueError,match="SHA-256 mismatch"):
        bi.verify_basalt_file(p,expected_sha256=hashlib.sha256(b"B"*37).hexdigest())
    other=tmp_path/"replacement";other.write_bytes(b"B"*37);before=p.stat();os.utime(other,ns=(before.st_atime_ns,before.st_mtime_ns))
    def swap(_opening,index):
        if index==1:
            try:other.replace(p)
            except PermissionError:pytest.skip("filesystem denied replacement of open artifact")
    reads,raw=_reader(monkeypatch,p,swap)
    with pytest.raises(ValueError,match="changed during hashing"):bi.verify_basalt_file(p)
    assert reads==[(37,37),(1,0)] and raw==[True]


def test_growth_then_restored_size_fails_at_one_extra_byte(monkeypatch,tmp_path):
    p=tmp_path/"fixture.pack";p.write_bytes(b"A"*37);_positive_file(p);before=p.stat()
    def change(opening,index):
        if index==1:
            with opening(p,"ab") as fp:fp.write(b"B"*64)
        elif index==2:
            with opening(p,"r+b") as fp:fp.truncate(37)
            os.utime(p,ns=(before.st_atime_ns,before.st_mtime_ns))
    reads,raw=_reader(monkeypatch,p,change)
    with pytest.raises(ValueError,match="changed during hashing"):
        bi.verify_basalt_file(p,expected_sha256=hashlib.sha256(b"A"*37).hexdigest())
    assert reads==[(37,37),(1,1)] and raw==[True]
    assert p.read_bytes()==b"A"*37 and p.stat().st_mtime_ns==before.st_mtime_ns
